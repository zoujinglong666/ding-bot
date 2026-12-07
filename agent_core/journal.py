# -*- coding: utf-8 -*-
"""最小事件日志：Journal 是事实源，Prompt 只是投影。事件落 SQLite。"""
from __future__ import annotations

import os
import uuid
from contextvars import ContextVar
from datetime import datetime

from .log_store import append_event
import contextlib

JOURNAL_ENABLED = os.getenv("AGENT_JOURNAL_ENABLED", "1") != "0"

TRACE_ID = ContextVar("journal_trace_id", default="-")
RUN_ID = ContextVar("journal_run_id", default="-")
SESSION_ID = ContextVar("journal_session_id", default="-")


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def set_context(trace_id: str = "", run_id: str = "", session_id: str = "") -> list:
    tokens = []
    if trace_id:
        tokens.append((TRACE_ID, TRACE_ID.set(trace_id)))
    if run_id:
        tokens.append((RUN_ID, RUN_ID.set(run_id)))
    if session_id:
        tokens.append((SESSION_ID, SESSION_ID.set(session_id)))
    return tokens


def reset_context(tokens: list) -> None:
    for var, token in reversed(tokens or []):
        with contextlib.suppress(ValueError):
            var.reset(token)


def emit(event: str, **payload) -> dict:
    """追加一条结构化事件；失败不影响主流程。"""
    record = {
        "ts": datetime.now().isoformat(timespec="milliseconds"),
        "event": event,
        "trace_id": TRACE_ID.get(),
        "run_id": RUN_ID.get(),
        "session_id": SESSION_ID.get(),
        "payload": payload,
    }
    if not JOURNAL_ENABLED:
        return record
    with contextlib.suppress(Exception):
        append_event(record)
    return record
