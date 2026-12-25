# -*- coding: utf-8 -*-
"""自我修复记录库（独立 SQLite，默认 self_repair.sqlite）。

只存修复结论与审计信息，不存原始日志；原始证据仍以 trace_id 指向
agent_logs.sqlite。回放/测试可通过显式 db_path 或 AGENT_STATE_DIR 隔离。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.agent_core.state_paths import state_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS repairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    trace_id TEXT NOT NULL UNIQUE,
    namespace TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT '',
    primary_kind TEXT NOT NULL DEFAULT '',
    failure_kinds TEXT NOT NULL DEFAULT '[]',
    actions TEXT NOT NULL DEFAULT '[]',
    root_cause TEXT NOT NULL DEFAULT '',
    advice TEXT NOT NULL DEFAULT '',
    model_used INTEGER NOT NULL DEFAULT 0,
    recurrence INTEGER NOT NULL DEFAULT 0,
    signature TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_repairs_ts ON repairs(ts);
CREATE INDEX IF NOT EXISTS idx_repairs_kind ON repairs(primary_kind);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def _parse_json(text: Any, fallback: Any) -> Any:
    try:
        data = json.loads(text or "")
    except Exception:
        return fallback
    return data if isinstance(data, type(fallback)) else fallback


class RepairStore:
    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path else (
            Path(os.getenv("SELF_REPAIR_DB", "").strip())
            if os.getenv("SELF_REPAIR_DB", "").strip()
            else state_path("self_repair.sqlite", "SELF_REPAIR_DB"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA)
                # 旧库迁移：recurrence 的判重维度从「大类」细化为「签名」
                # （如 tool_failure:contacts:invalid_args），避免不同工具的失败互相抬价。
                cols = {str(r["name"]) for r in
                        conn.execute("PRAGMA table_info(repairs)").fetchall()}
                if "signature" not in cols:
                    conn.execute(
                        "ALTER TABLE repairs ADD COLUMN signature TEXT NOT NULL DEFAULT ''")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_repairs_signature"
                    " ON repairs(signature, ts)")
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        item = dict(row)
        item["failure_kinds"] = _parse_json(item.get("failure_kinds"), [])
        item["actions"] = _parse_json(item.get("actions"), [])
        item["evidence"] = _parse_json(item.get("evidence"), {})
        item["model_used"] = bool(item.get("model_used"))
        return item

    def record(self, repair: dict) -> None:
        fields = {
            "ts": str(repair.get("ts") or ""),
            "trace_id": str(repair.get("trace_id") or ""),
            "namespace": str(repair.get("namespace") or ""),
            "status": str(repair.get("status") or ""),
            "severity": str(repair.get("severity") or ""),
            "primary_kind": str(repair.get("primary_kind") or ""),
            "failure_kinds": json.dumps(repair.get("failure_kinds") or [],
                                        ensure_ascii=False),
            "actions": json.dumps(repair.get("actions") or [], ensure_ascii=False),
            "root_cause": str(repair.get("root_cause") or "")[:500],
            "advice": str(repair.get("advice") or "")[:500],
            "model_used": 1 if repair.get("model_used") else 0,
            "recurrence": int(repair.get("recurrence") or 0),
            "signature": str(repair.get("signature") or "")[:160],
            "summary": str(repair.get("summary") or "")[:500],
            "evidence": json.dumps(repair.get("evidence") or {}, ensure_ascii=False),
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO repairs(ts, trace_id, namespace, status, severity,"
                    " primary_kind, failure_kinds, actions, root_cause, advice,"
                    " model_used, recurrence, signature, summary, evidence)"
                    " VALUES(:ts, :trace_id, :namespace, :status, :severity,"
                    " :primary_kind, :failure_kinds, :actions, :root_cause, :advice,"
                    " :model_used, :recurrence, :signature, :summary, :evidence)"
                    " ON CONFLICT(trace_id) DO UPDATE SET"
                    " ts=excluded.ts, namespace=excluded.namespace,"
                    " status=excluded.status, severity=excluded.severity,"
                    " primary_kind=excluded.primary_kind,"
                    " failure_kinds=excluded.failure_kinds,"
                    " actions=excluded.actions, root_cause=excluded.root_cause,"
                    " advice=excluded.advice, model_used=excluded.model_used,"
                    " recurrence=excluded.recurrence, signature=excluded.signature,"
                    " summary=excluded.summary, evidence=excluded.evidence",
                    fields)
                conn.commit()
            finally:
                conn.close()

    def get(self, trace_id: str) -> dict | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM repairs WHERE trace_id = ?",
                    (str(trace_id or ""),)).fetchone()
            finally:
                conn.close()
        return self._row(row)

    def list_recent(self, limit: int = 50, status: str = "") -> list[dict]:
        sql = "SELECT * FROM repairs"
        args: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit or 50), 500)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, args).fetchall()
            finally:
                conn.close()
        return [x for x in (self._row(r) for r in rows) if x]

    def count_recent_kind(self, primary_kind: str, since_ts: str,
                          exclude_trace: str = "") -> int:
        if not primary_kind:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM repairs WHERE primary_kind = ?"
                    " AND ts >= ? AND trace_id != ?",
                    (primary_kind, str(since_ts or ""), str(exclude_trace or ""))
                ).fetchone()
            finally:
                conn.close()
        return int(row["n"] if row else 0)

    def count_recent_signature(self, signature: str, since_ts: str,
                               exclude_trace: str = "") -> int:
        """按失败签名统计近期重复次数；旧记录 signature 为空时回退 primary_kind。"""
        sig = str(signature or "")
        if not sig:
            return 0
        kind = sig.split(":", 1)[0]
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM repairs WHERE"
                    " (signature = ? OR (signature = '' AND primary_kind = ?))"
                    " AND ts >= ? AND trace_id != ?",
                    (sig, kind, str(since_ts or ""), str(exclude_trace or ""))
                ).fetchone()
            finally:
                conn.close()
        return int(row["n"] if row else 0)

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (str(key),)).fetchone()
            finally:
                conn.close()
        return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(key), str(value)))
                conn.commit()
            finally:
                conn.close()


__all__ = ["RepairStore"]
