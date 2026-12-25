# -*- coding: utf-8 -*-
"""SQLite 日志存储：Journal 事件、请求 Trace、控制台输出统一落库。

写入模型：调用方只入队（微秒级、不阻塞事件循环），由单个后台线程串行落库。
此前每次 append 都新建连接 + 加全局锁 + 同步 commit，一条 print 就能卡住
事件循环（console_logs 由 sqlite_stdout 挂接在 print 上，频率极高）。
"""
from __future__ import annotations

import ast
import atexit
import json
import os
import queue
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
import contextlib

from app.agent_core.state_paths import state_path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = state_path("agent_logs.sqlite", "AGENT_LOG_DB")

_LOCK = threading.RLock()
_INITIALIZED = False

_QUEUE: queue.SimpleQueue[tuple[str, object] | None] = queue.SimpleQueue()
_WORKER: threading.Thread | None = None
_WORKER_LOCK = threading.Lock()
_QUEUE_MAX = int(os.getenv("AGENT_LOG_QUEUE_MAX", "20000") or 20000)
_PENDING = 0
_PENDING_LOCK = threading.Lock()

_EVT_LINE_RE = re.compile(r"^\[EVT\]\s+(.+?)@([^:]+):\s+(.*)$")


def _parse_log_time(value) -> datetime | None:
    """解析日志时间：ISO 字符串、秒/毫秒时间戳都接受。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if raw.isdigit():
            number = int(raw)
            return datetime.fromtimestamp(number / (1000 if number > 10_000_000_000 else 1))
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _unquote_log_repr(raw: str) -> str:
    """console_logs 里的 [EVT] 内容是 repr；截断导致 literal_eval 失败时退化为去引号。"""
    text = str(raw or "").strip()
    try:
        value = ast.literal_eval(text)
        if isinstance(value, str):
            return value.strip()
    except (ValueError, SyntaxError):
        pass
    return text.strip("'\"").strip()


def recent_console_message(sender: str, group_suffix: str, before_ts,
                           window_sec: int = 300) -> str:
    """从本地 [EVT] 日志找回撤回前原话；只读，不写库。

    撤回事件本身不带内容，远端 messages-mget 又常把已撤回消息替换成占位文本。
    入站消息在 console_logs 有 `[EVT] 姓名@群尾8位: '原话'`，这里按
    「发送人 + 群 + 撤回时间之前」取最近一条，作为可解释的兜底证据。
    """
    if not DB_PATH.exists():
        return ""
    end = _parse_log_time(before_ts) or datetime.now()
    start = end - timedelta(seconds=max(1, int(window_sec)))
    lo = start.isoformat(timespec="milliseconds")
    hi = (end + timedelta(seconds=2)).isoformat(timespec="milliseconds")
    candidates = {str(sender or "").strip()}
    suffix = str(group_suffix or "").strip()
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        rows = conn.execute(
            "select ts, line from console_logs where ts between ? and ? order by ts desc",
            (lo, hi)).fetchall()
        conn.close()
    except sqlite3.Error:
        return ""
    for _, line in rows:
        match = _EVT_LINE_RE.match(str(line or ""))
        if not match:
            continue
        msg_sender, group, raw_content = match.groups()
        msg_sender = msg_sender.strip()
        if suffix and suffix not in group:
            continue
        if candidates and not any(
                name and (name == msg_sender or name in msg_sender or msg_sender in name)
                for name in candidates):
            continue
        text = _unquote_log_repr(raw_content)
        if text:
            return text
    return ""


def chat_messages_since(chat_id: str, since_iso: str, *, limit: int = 12,
                        exclude_sender: str = "") -> list[dict]:
    """读取某群在 since 之后的其他成员消息（会话上下文/群聊取证共用）。

    先 flush 保证刚入队的消息可见；按 conversation_id 或 conv_suffix 匹配群，
    取最近 limit 条后按时间升序返回。
    """
    cid = str(chat_id or "").strip()
    if not cid or not DB_PATH.exists():
        return []
    with contextlib.suppress(Exception):
        flush()
    suffix = cid[-8:]
    sql = [
        "select sender, sender_id, content, ts, message_id from chat_messages",
        "where (conversation_id = ? or conv_suffix = ?) and ts >= ? and content <> ''",
    ]
    params: list = [cid, suffix, str(since_iso or "")]
    if exclude_sender:
        sql.append("and sender <> ?")
        params.append(str(exclude_sender))
    sql.append("order by ts desc, id desc limit ?")
    params.append(max(1, int(limit or 1)))
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        rows = conn.execute(" ".join(sql), params).fetchall()
        conn.close()
    except sqlite3.Error:
        return []
    rows.reverse()
    return [
        {"sender": sender, "sender_id": sender_id, "content": content,
         "ts": ts, "message_id": message_id}
        for sender, sender_id, content, ts, message_id in rows
    ]


def recent_chat_message(message_id: str, sender: str, group_suffix: str, before_ts,
                        window_sec: int = 300) -> str:
    """撤回取原话的唯一入口：chat_messages 结构化表优先，console 文本解析兜底。

    ① 撤回事件带的 messageId 与入站消息流的 message_id 同空间时，按 id 精确命中；
    ② id 对不上（不同 id 空间/流事件缺 id）时，退回「发送人 + 群 + 撤回时间窗」；
    ③ chat_messages 建表前的历史消息只有 console_logs 的 [EVT] 文本行，最后兜底解析。
    """
    if not DB_PATH.exists():
        return ""
    end = _parse_log_time(before_ts) or datetime.now()
    start = end - timedelta(seconds=max(1, int(window_sec)))
    lo = start.isoformat(timespec="milliseconds")
    hi = (end + timedelta(seconds=2)).isoformat(timespec="milliseconds")
    suffix = str(group_suffix or "").strip()
    candidates = {str(sender or "").strip()}
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        if str(message_id or "").strip():
            row = conn.execute(
                "select content from chat_messages "
                "where message_id = ? and content <> '' and ts <= ? "
                "order by ts desc limit 1",
                (str(message_id).strip(), hi)).fetchone()
            if row and str(row[0] or "").strip():
                conn.close()
                return str(row[0]).strip()
        rows = conn.execute(
            "select sender, content from chat_messages "
            "where conv_suffix = ? and content <> '' and ts between ? and ? "
            "order by ts desc limit 200",
            (suffix, lo, hi)).fetchall()
        conn.close()
    except sqlite3.Error:
        rows = []
    for msg_sender, content in rows:
        msg_sender = str(msg_sender or "").strip()
        if candidates and not any(
                name and (name == msg_sender or name in msg_sender or msg_sender in name)
                for name in candidates):
            continue
        text = str(content or "").strip()
        if text:
            return text
    return recent_console_message(sender, group_suffix, before_ts, window_sec)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS journal_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    event TEXT NOT NULL,
    trace_id TEXT NOT NULL DEFAULT '-',
    run_id TEXT NOT NULL DEFAULT '-',
    session_id TEXT NOT NULL DEFAULT '-',
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_journal_event_ts ON journal_events(ts);
CREATE INDEX IF NOT EXISTS idx_journal_event_trace ON journal_events(trace_id);

CREATE TABLE IF NOT EXISTS request_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    chat_id TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    sender_id TEXT NOT NULL DEFAULT '',
    question_len INTEGER NOT NULL DEFAULT 0,
    question_sha TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    intent TEXT NOT NULL DEFAULT '',
    plan_tools TEXT NOT NULL DEFAULT '[]',
    tools TEXT NOT NULL DEFAULT '[]',
    tool_failures INTEGER NOT NULL DEFAULT 0,
    write_denied INTEGER NOT NULL DEFAULT 0,
    rate_limited INTEGER NOT NULL DEFAULT 0,
    session_active INTEGER NOT NULL DEFAULT 0,
    session_trigger TEXT NOT NULL DEFAULT '',
    session_end TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_trace_trace_id ON request_traces(trace_id);

CREATE TABLE IF NOT EXISTS console_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    line TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    conv_suffix TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    sender_id TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chat_msg_mid ON chat_messages(message_id);
CREATE INDEX IF NOT EXISTS idx_chat_msg_ts ON chat_messages(ts);

CREATE TABLE IF NOT EXISTS write_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    tool TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    sender_id TEXT NOT NULL DEFAULT '',
    chat_id TEXT NOT NULL DEFAULT '',
    ok INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_write_audit_ts ON write_audits(ts);
"""


def _connect() -> sqlite3.Connection:
    global _INITIALIZED
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    if not _INITIALIZED:
        with _LOCK:
            conn.executescript(_SCHEMA)
            # 旧库增量迁移：会话触发观测字段（session_active/session_trigger/session_end）
            cols = {row[1] for row in conn.execute("PRAGMA table_info(request_traces)")}
            for name, ddl in (
                    ("session_active", "INTEGER NOT NULL DEFAULT 0"),
                    ("session_trigger", "TEXT NOT NULL DEFAULT ''"),
                    ("session_end", "TEXT NOT NULL DEFAULT ''")):
                if name not in cols:
                    conn.execute(f"ALTER TABLE request_traces ADD COLUMN {name} {ddl}")
            conn.commit()
            _INITIALIZED = True
    return conn


def _ts() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _write_event(conn: sqlite3.Connection, record: dict) -> None:
    payload = json.dumps(record.get("payload") or {}, ensure_ascii=False, default=str)
    conn.execute(
        "INSERT INTO journal_events(ts,event,trace_id,run_id,session_id,payload) "
        "VALUES(?,?,?,?,?,?)",
        (record.get("ts") or _ts(), str(record.get("event") or ""),
         str(record.get("trace_id") or "-"), str(record.get("run_id") or "-"),
         str(record.get("session_id") or "-"), payload),
    )


def _write_trace(conn: sqlite3.Connection, record: dict) -> None:
    conn.execute(
        "INSERT INTO request_traces(trace_id,ts,chat_id,sender,sender_id,question_len,"
        "question_sha,latency_ms,intent,plan_tools,tools,tool_failures,write_denied,"
        "rate_limited,session_active,session_trigger,session_end,error) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(record.get("trace_id") or ""), record.get("ts") or _ts(),
         str(record.get("chat_id") or ""), str(record.get("sender") or ""),
         str(record.get("sender_id") or ""), int(record.get("question_len") or 0),
         str(record.get("question_sha") or ""), int(record.get("latency_ms") or 0),
         str(record.get("intent") or ""),
         json.dumps(record.get("plan_tools") or [], ensure_ascii=False),
         json.dumps(record.get("tools") or [], ensure_ascii=False),
         int(record.get("tool_failures") or 0), int(record.get("write_denied") or 0),
         int(record.get("rate_limited") or 0),
         int(record.get("session_active") or 0),
         str(record.get("session_trigger") or ""),
         str(record.get("session_end") or ""),
         str(record.get("error") or "")),
    )


def _write_console(conn: sqlite3.Connection, line: str) -> None:
    conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)", (_ts(), str(line)[:8000]))


def _write_chat_message(conn: sqlite3.Connection, record: dict) -> None:
    conv = str(record.get("conversation_id") or "")
    mid = str(record.get("message_id") or "").strip()
    # 2026-12-21：chat_messages 写入按 messageId 幂等。
    # 事件流与历史补偿会先后投递同一条消息，旧实现无条件 INSERT 导致同一条消息
    # 落库多行（一次事故 18 条唯一 message_id 写出 85 行）；首条记录的时间是
    # 最接近原始消息时间的，重复投递直接忽略，不覆盖原 ts。
    if mid:
        exists = conn.execute(
            "SELECT 1 FROM chat_messages WHERE message_id=? LIMIT 1",
            (mid,)).fetchone()
        if exists:
            return
    raw_ts = record.get("ts")
    parsed = _parse_log_time(raw_ts) if raw_ts else None
    ts = (parsed.isoformat(timespec="milliseconds") if parsed
          else (str(raw_ts) if raw_ts else _ts()))
    conn.execute(
        "INSERT INTO chat_messages(ts,conversation_id,conv_suffix,sender,sender_id,"
        "message_id,content) VALUES(?,?,?,?,?,?,?)",
        (ts, conv, conv[-8:],
         str(record.get("sender") or ""), str(record.get("sender_id") or ""),
         mid, str(record.get("content") or "")[:4000]),
    )


def _write_audit(conn: sqlite3.Connection, record: dict) -> None:
    payload = {k: v for k, v in record.items()
               if k not in ("ts", "tool", "sender", "sender_id", "chat_id", "ok", "reason")}
    conn.execute(
        "INSERT INTO write_audits(ts,tool,sender,sender_id,chat_id,ok,reason,payload) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (record.get("ts") or _ts(), str(record.get("tool") or ""),
         str(record.get("sender") or ""), str(record.get("sender_id") or ""),
         str(record.get("chat_id") or ""), int(bool(record.get("ok"))),
         str(record.get("reason") or ""),
         json.dumps(payload, ensure_ascii=False, default=str)),
    )


_WRITERS = {
    "event": _write_event,
    "trace": _write_trace,
    "console": _write_console,
    "audit": _write_audit,
    "chat_msg": _write_chat_message,
}


def _worker_loop() -> None:
    """单线程串行落库：复用连接，避免每条日志开连接 + 全局锁。"""
    global _PENDING
    conn: sqlite3.Connection | None = None
    conn_path: Path | None = None
    while True:
        item = _QUEUE.get()
        if item is None:
            break
        kind, payload = item
        try:
            # DB_PATH 被切换（测试用临时库、运维改路径）时必须重连，
            # 否则会继续往旧库写，调用方查新库就 no such table。
            if conn is None or conn_path != DB_PATH:
                if conn is not None:
                    with contextlib.suppress(sqlite3.Error):
                        conn.close()
                conn = _connect()
                conn_path = DB_PATH
            writer = _WRITERS.get(kind)
            if writer is not None:
                writer(conn, payload)
                conn.commit()
        except Exception as exc:  # noqa: BLE001 日志失败不能影响主流程
            # 连接可能已坏：丢弃并下次重建
            try:
                if conn is not None:
                    conn.close()
            except sqlite3.Error:
                pass
            conn = None
            conn_path = None
            if kind != "console":
                print(f"[LOG] 写入失败({kind}): {type(exc).__name__}: {exc}")
        finally:
            with _PENDING_LOCK:
                _PENDING = max(0, _PENDING - 1)
    if conn is not None:
        with contextlib.suppress(sqlite3.Error):
            conn.close()


def _ensure_worker() -> None:
    global _WORKER
    if _WORKER is not None and _WORKER.is_alive():
        return
    with _WORKER_LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_worker_loop, name="log-store", daemon=True)
        _WORKER.start()
        atexit.register(flush)


def _write_sync(kind: str, payload) -> bool:
    """队列满时的同步兜底写入；用原始 stderr，避免再次进入被包装的 print。"""
    writer = _WRITERS.get(kind)
    if writer is None:
        return False
    conn: sqlite3.Connection | None = None
    try:
        with _LOCK:
            conn = _connect()
            writer(conn, payload)
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 日志失败不能影响业务主流程
        sys.__stderr__.write(f"[LOG] 同步写入失败({kind}): {type(exc).__name__}: {exc}\n")
        return False
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()


def _enqueue(kind: str, payload) -> None:
    """入队即返回；队列满时控制台可丢，事件/审计/trace 同步落库。"""
    global _PENDING
    # 2026-12-08 修复：把告警移出锁，并对非 console 日志同步落库。
    # 原因：旧实现在持有非重入 _PENDING_LOCK 时调用 print，而 SQLite stdout
    # 包装会把 print 再次送入 _enqueue，造成重入死锁；同时队列满时连审计
    # 和 Journal 都会丢弃，与“事件/审计不可丢”的设计承诺矛盾。
    with _PENDING_LOCK:
        full = _PENDING >= _QUEUE_MAX
        if not full:
            _PENDING += 1
    if full:
        if kind == "console":
            return
        if _write_sync(kind, payload):
            sys.__stderr__.write(f"[LOG] 队列积压，{kind} 已同步落库\n")
        else:
            sys.__stderr__.write(f"[LOG] 队列积压且同步落库失败，丢弃 {kind}\n")
        return
    _ensure_worker()
    _QUEUE.put((kind, payload))


def flush(timeout: float = 5.0) -> bool:
    """等待队列落库完成（测试与退出时使用）。"""
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        with _PENDING_LOCK:
            if _PENDING == 0:
                return True
        time.sleep(0.01)
    return False


def append_event(record: dict) -> None:
    _enqueue("event", dict(record or {}))


def append_trace(record: dict) -> None:
    _enqueue("trace", dict(record or {}))


def append_console(line: str) -> None:
    _enqueue("console", str(line))


def append_chat_message(record: dict) -> None:
    _enqueue("chat_msg", dict(record or {}))


def append_write_audit(record: dict) -> None:
    _enqueue("audit", dict(record or {}))


def _ensure_schema() -> None:
    """导入时同步建表。

    写入已异步化，若建表也放在后台线程里，调用方「写完立即查库」会撞上
    no such table（实测 test_audit_and_journal 因此失败）。建表是一次性成本。
    """
    try:
        conn = _connect()
        conn.close()
    except sqlite3.Error as exc:
        print(f"[LOG] 初始化表结构失败：{type(exc).__name__}: {exc}")


_ensure_schema()
