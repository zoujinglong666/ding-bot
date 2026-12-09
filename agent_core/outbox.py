# -*- coding: utf-8 -*-
"""写操作 outbox：幂等占位 + 投递状态机 + 可注入对账。

状态：pending -> sent -> confirmed
            -> unknown -> reconcile -> confirmed / failed
            -> failed
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from collections.abc import Callable

from .state_paths import state_path

DB_PATH = str(state_path("outbox.sqlite", "V2_OUTBOX_DB"))
# 2026-12-08 修复：pending/failed 超过该时长允许重新占位。
# 原因：进程在 claim 后、真正发送前崩溃会永久留下 pending；失败态也需要可恢复。
RECOVERY_SECONDS = max(30, int(os.getenv("OUTBOX_RECOVERY_SECONDS", "300") or 300))


def make_key(chat_id: str, tool: str, recipient: str, purpose: str,
             payload: str, request_id: str = "", window_seconds: int = 0) -> str:
    """生成幂等键；request_id 或时间窗让“合法重复发送”不再永久被拦。

    2026-12-08 修复：新增 request_id / window_seconds。
    原因：旧幂等键只有业务内容，完全相同的后续合法请求会被永久拒绝。
    """
    bucket = int(time.time() // window_seconds) if window_seconds > 0 else 0
    raw = (f"{chat_id}|{tool}|{recipient}|{purpose}|{payload}"
           f"|{bucket}|{request_id}")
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
        with self._lock, contextlib.closing(self._connect()) as conn, conn:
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
        """占位成功返回 True；陈旧 pending/failed 允许恢复后重试。

        2026-12-08 修复：同键不再无条件永久拒绝。
        原因：旧实现无法区分“正在发送”和“崩溃后遗留”，导致合法重试被永久拦截。
        """
        now_dt = datetime.now()
        now = now_dt.isoformat(timespec="seconds")
        cutoff = (now_dt - timedelta(seconds=RECOVERY_SECONDS)).isoformat(timespec="seconds")
        ctx = json.dumps(context or {}, ensure_ascii=False)
        with self._lock, contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT state, updated_at FROM outbox WHERE idempotency_key=?",
                (key,)).fetchone()
            if row is not None:
                if row["state"] in {"pending", "failed"} and row["updated_at"] < cutoff:
                    conn.execute(
                        "UPDATE outbox SET state='pending', attempts=attempts+1, "
                        "context=?, last_error='reclaimed', updated_at=? "
                        "WHERE idempotency_key=?", (ctx, now, key))
                    return True
                return False
            cur = conn.execute(
                "INSERT OR IGNORE INTO outbox "
                "(idempotency_key, tool, chat_id, recipient, purpose, payload_hash, "
                " state, attempts, context, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, tool, str(chat_id or ""), recipient, purpose, payload_hash,
                 "pending", 0, ctx, now, now))
            return cur.rowcount > 0

    def mark(self, key: str, state: str, error: str | None = None) -> None:
        allowed = {"pending", "sent", "unknown", "confirmed", "failed"}
        if state not in allowed:
            raise ValueError(f"非法 outbox 状态: {state}")
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE outbox SET state=?, last_error=?, attempts=attempts+1, updated_at=? "
                "WHERE idempotency_key=?", (state, error or "", now, key))

    def get(self, key: str) -> dict | None:
        with self._lock, contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM outbox WHERE idempotency_key=?", (key,)).fetchone()
        return dict(row) if row else None

    def awaiting_reconcile(self, limit: int = 50) -> list[dict]:
        # 2026-12-08 修复：把超过恢复期的 pending/failed 也纳入对账。
        # 原因：进程崩溃遗留的 pending 原先永不进入对账，无法恢复也无法确认失败。
        cutoff = (datetime.now() - timedelta(seconds=RECOVERY_SECONDS)).isoformat(
            timespec="seconds")
        with self._lock, contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE state IN ('sent','unknown') "
                "OR (state IN ('pending','failed') AND updated_at < ?) "
                "ORDER BY updated_at LIMIT ?", (cutoff, limit)).fetchall()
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
