# -*- coding: utf-8 -*-
"""写操作 outbox：幂等占位 + 投递状态机 + 可注入对账。

状态：pending -> sent -> confirmed
            -> unknown -> reconcile -> confirmed / failed
            -> failed
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime
from collections.abc import Callable

DB_PATH = os.getenv("V2_OUTBOX_DB", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "outbox.sqlite"))


def make_key(chat_id: str, tool: str, recipient: str, purpose: str,
             payload: str) -> str:
    raw = f"{chat_id}|{tool}|{recipient}|{purpose}|{payload}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class Outbox:
    def __init__(self, path: str | None = None):
        self.path = str(path or DB_PATH)
        self._lock = threading.RLock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS outbox (
                    idempotency_key TEXT PRIMARY KEY,
                    tool TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    context TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox_state ON outbox(state)")

    def claim(self, key: str, tool: str, chat_id: str, recipient: str,
              purpose: str, payload_hash: str, context: dict | None = None) -> bool:
        """占位成功返回 True；同键已存在一律拒绝，防止重复写入。"""
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO outbox "
                "(idempotency_key, tool, chat_id, recipient, purpose, payload_hash, "
                " state, attempts, context, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, tool, chat_id, recipient, purpose, payload_hash,
                 "pending", 0, json.dumps(context or {}, ensure_ascii=False), now, now))
            return cur.rowcount > 0

    def mark(self, key: str, state: str, error: str | None = None) -> None:
        allowed = {"pending", "sent", "unknown", "confirmed", "failed"}
        if state not in allowed:
            raise ValueError(f"非法 outbox 状态: {state}")
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE outbox SET state=?, last_error=?, attempts=attempts+1, updated_at=? "
                "WHERE idempotency_key=?", (state, error or "", now, key))

    def get(self, key: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM outbox WHERE idempotency_key=?", (key,)).fetchone()
        return dict(row) if row else None

    def awaiting_reconcile(self, limit: int = 50) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE state IN ('sent','unknown') "
                "ORDER BY updated_at LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def reconcile(self, checker: Callable[[dict], str]) -> dict[str, int]:
        """checker 返回 confirmed / failed / unknown；未知保持现状。"""
        stats = {"confirmed": 0, "failed": 0, "unknown": 0}
        for row in self.awaiting_reconcile():
            try:
                verdict = str(checker(row) or "unknown").lower()
            except Exception as e:
                verdict = "unknown"
                row["check_error"] = f"{type(e).__name__}: {e}"
            if verdict not in stats:
                verdict = "unknown"
            if verdict != "unknown":
                self.mark(row["idempotency_key"], verdict)
            stats[verdict] += 1
        return stats


OUTBOX = Outbox()
