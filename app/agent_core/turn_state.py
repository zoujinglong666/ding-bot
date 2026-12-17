# -*- coding: utf-8 -*-
"""跨轮状态的唯一持久化入口：澄清挂起、请假草稿、禅道待确认等。

进程内 dict 重启即丢、多 worker 不共享；这里用 sqlite + 线程锁统一：
- kind/key 维度隔离，值与 TTL 一起落库；
- 读取时自动清理过期项；
- 提供 MutableMapping 接口，旧调用 `d[k]` / `d.get` / `pop` / `clear` 不需改。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import MutableMapping
from contextlib import contextmanager
from typing import Any

from app.agent_core.state_paths import state_path

DEFAULT_TTL = 900


class StateDict(MutableMapping):
    def __init__(self, kind: str, db_path: str | None = None):
        self.kind = str(kind or "default")
        self.db_path = str(db_path or os.getenv("TURN_STATE_DB", "").strip()
                           or state_path("turn_state.sqlite", "TURN_STATE_DB"))
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def locked(self):
        """复合读-改-写用的统一锁（唯一一份，调用方不再自建锁）。"""
        with self._lock:
            yield

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            with __import__("contextlib").suppress(sqlite3.Error):
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS turn_state ("
                "kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
                "expires REAL NOT NULL, PRIMARY KEY(kind, key))")
            conn.execute("CREATE INDEX IF NOT EXISTS turn_state_exp ON turn_state(expires)")

    def _rows(self, conn: sqlite3.Connection) -> list[tuple[str, str, float]]:
        now = time.time()
        conn.execute("DELETE FROM turn_state WHERE expires <= ?", (now,))
        return [r for r in conn.execute(
            "SELECT key, value, expires FROM turn_state WHERE kind=?", (self.kind,))]

    def set(self, key: str, value: Any, ttl: int | float = DEFAULT_TTL) -> None:
        expires = time.time() + max(1, int(ttl))
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO turn_state(kind,key,value,expires) VALUES(?,?,?,?) "
                "ON CONFLICT(kind,key) DO UPDATE SET value=excluded.value, "
                "expires=excluded.expires",
                (self.kind, str(key), json.dumps(value, ensure_ascii=False), expires))

    def __getitem__(self, key: str) -> Any:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT value, expires FROM turn_state WHERE kind=? AND key=?",
                (self.kind, str(key))).fetchone()
            if not row or float(row[1]) <= time.time():
                if row:
                    conn.execute("DELETE FROM turn_state WHERE kind=? AND key=?",
                                 (self.kind, str(key)))
                raise KeyError(key)
            return json.loads(row[0])

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)

    def __delitem__(self, key: str) -> None:
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM turn_state WHERE kind=? AND key=?",
                               (self.kind, str(key)))
            if not cur.rowcount:
                raise KeyError(key)

    def __iter__(self):
        with self._lock, self._conn() as conn:
            return iter([r[0] for r in self._rows(conn)])

    def __len__(self) -> int:
        with self._lock, self._conn() as conn:
            return len(self._rows(conn))

    def clear(self) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM turn_state WHERE kind=?", (self.kind,))


def clear_all() -> None:
    """测试隔离用：清空整张表。"""
    db = str(os.getenv("TURN_STATE_DB", "").strip()
             or state_path("turn_state.sqlite", "TURN_STATE_DB"))
    conn = sqlite3.connect(db, timeout=10)
    try:
        conn.execute("DROP TABLE IF EXISTS turn_state")
    finally:
        conn.close()
