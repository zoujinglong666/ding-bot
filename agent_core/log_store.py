# -*- coding: utf-8 -*-
"""SQLite 日志存储：Journal 事件、请求 Trace、控制台输出统一落库。

写入模型：调用方只入队（微秒级、不阻塞事件循环），由单个后台线程串行落库。
此前每次 append 都新建连接 + 加全局锁 + 同步 commit，一条 print 就能卡住
事件循环（console_logs 由 sqlite_stdout 挂接在 print 上，频率极高）。
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
import contextlib

from agent_core.state_paths import state_path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = state_path("agent_logs.sqlite", "AGENT_LOG_DB")

_LOCK = threading.RLock()
_INITIALIZED = False

_QUEUE: queue.SimpleQueue[tuple[str, object] | None] = queue.SimpleQueue()
_WORKER: threading.Thread | None = None
_WORKER_LOCK = threading.Lock()
_QUEUE_MAX = int(os.getenv("AGENT_LOG_QUEUE_MAX", "20000") or 20000)
_PENDING = 0
_PENDING_LOCK = threading.Lock()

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
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_trace_trace_id ON request_traces(trace_id);

CREATE TABLE IF NOT EXISTS console_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    line TEXT NOT NULL
);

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
        "rate_limited,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(record.get("trace_id") or ""), record.get("ts") or _ts(),
         str(record.get("chat_id") or ""), str(record.get("sender") or ""),
         str(record.get("sender_id") or ""), int(record.get("question_len") or 0),
         str(record.get("question_sha") or ""), int(record.get("latency_ms") or 0),
         str(record.get("intent") or ""),
         json.dumps(record.get("plan_tools") or [], ensure_ascii=False),
         json.dumps(record.get("tools") or [], ensure_ascii=False),
         int(record.get("tool_failures") or 0), int(record.get("write_denied") or 0),
         int(record.get("rate_limited") or 0), str(record.get("error") or "")),
    )


def _write_console(conn: sqlite3.Connection, line: str) -> None:
    conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)", (_ts(), str(line)[:8000]))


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
