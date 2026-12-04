# -*- coding: utf-8 -*-
"""SQLite 日志存储：Journal 事件、请求 Trace、控制台输出统一落库。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("AGENT_LOG_DB", str(ROOT / "agent_logs.sqlite")))

_LOCK = threading.RLock()
_INITIALIZED = False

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


def append_event(record: dict) -> None:
    payload = json.dumps(record.get("payload") or {}, ensure_ascii=False, default=str)
    with _LOCK, _connect() as conn:
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,run_id,session_id,payload) "
            "VALUES(?,?,?,?,?,?)",
            (record.get("ts") or _ts(), str(record.get("event") or ""),
             str(record.get("trace_id") or "-"), str(record.get("run_id") or "-"),
             str(record.get("session_id") or "-"), payload),
        )


def append_trace(record: dict) -> None:
    with _LOCK, _connect() as conn:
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


def append_console(line: str) -> None:
    with _LOCK, _connect() as conn:
        conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)", (_ts(), str(line)[:8000]))


def append_write_audit(record: dict) -> None:
    payload = {k: v for k, v in record.items()
               if k not in ("ts", "tool", "sender", "sender_id", "chat_id", "ok", "reason")}
    with _LOCK, _connect() as conn:
        conn.execute(
            "INSERT INTO write_audits(ts,tool,sender,sender_id,chat_id,ok,reason,payload) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (record.get("ts") or _ts(), str(record.get("tool") or ""),
             str(record.get("sender") or ""), str(record.get("sender_id") or ""),
             str(record.get("chat_id") or ""), int(bool(record.get("ok"))),
             str(record.get("reason") or ""),
             json.dumps(payload, ensure_ascii=False, default=str)),
        )
