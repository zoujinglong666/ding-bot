# -*- coding: utf-8 -*-
"""群级长期记忆（P1/P2）：Atom 存储与召回 + 候选审核 + Journal 审计。

借鉴 Octop Memory 的核心思路，但只保留本项目需要的部分：
- 写入先进候选（Candidate），管理员审核后才成为正式记忆（Atom）
- 新旧结论冲突不静默删除：旧条目标记 superseded，并写 Journal 留痕
- 召回只返回已生效 Atom，原始对话证据不自动进 prompt

零第三方依赖：标准库 sqlite3 + JSON。
"""
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

KINDS = ("Fact", "Preference", "Decision", "Task")

STATUS_CN = {
    "active": "生效",
    "superseded": "已替代",
    "pending": "待审核",
    "approved": "已通过",
    "rejected": "已拒绝",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS atoms(
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    confidence TEXT NOT NULL DEFAULT 'asserted',
    assertion_type TEXT NOT NULL DEFAULT 'user_statement'
);
CREATE INDEX IF NOT EXISTS idx_atoms_ns ON atoms(namespace, status, kind);

CREATE TABLE IF NOT EXISTS candidates(
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_by TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    reviewed_by TEXT NOT NULL DEFAULT '',
    reviewed_at REAL NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    confidence TEXT NOT NULL DEFAULT 'asserted',
    assertion_type TEXT NOT NULL DEFAULT 'user_statement'
);
CREATE INDEX IF NOT EXISTS idx_candidates_ns ON candidates(namespace, status);

CREATE TABLE IF NOT EXISTS journal(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    namespace TEXT NOT NULL DEFAULT '',
    atom_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    before TEXT NOT NULL DEFAULT '',
    after TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_journal_ns ON journal(namespace, created_at);
"""


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone(timedelta(hours=8))
                                      ).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _bigrams(text: str) -> set[str]:
    """中文没有空格，用 2-gram 做轻量相关度匹配（无需分词/向量）"""
    grams: set[str] = set()
    for token in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]+", (text or "").lower()):
        if len(token) <= 2:
            grams.add(token)
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


def _field(row: sqlite3.Row, name: str, default: str) -> str:
    """兼容存量库：列存在才读，否则返回默认值。"""
    try:
        return str(row[name] or default)
    except (IndexError, KeyError):
        return default


def _evidence_list(row: sqlite3.Row) -> list[str]:
    raw = _field(row, "evidence_refs", "[]")
    try:
        val = json.loads(raw)
        return [str(x) for x in val] if isinstance(val, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _row_atom(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "namespace": row["namespace"],
        "kind": row["kind"],
        "topic": row["topic"],
        "content": row["content"],
        "scope": row["scope"],
        "source": row["source"],
        "status": row["status"],
        "superseded_by": row["superseded_by"],
        "created_by": row["created_by"],
        "updated_at": _iso(row["updated_at"]),
        "evidence_refs": _evidence_list(row),
        "confidence": _field(row, "confidence", "asserted"),
        "assertion_type": _field(row, "assertion_type", "user_statement"),
    }


class MemoryStore:
    """SQLite 长期记忆库：一个 namespace = 一个群/一个用户"""

    def __init__(self, db_path: str):
        self.db_path = str(db_path or "memory.sqlite")
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            # 存量库迁移：旧库没有幻觉溯源字段，逐列补齐（SQLite 无 ADD COLUMN IF NOT EXISTS）
            self._migrate_grounding_columns()
            self._conn.commit()

    def _migrate_grounding_columns(self) -> None:
        for table in ("atoms", "candidates"):
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in (
                ("evidence_refs", "TEXT NOT NULL DEFAULT '[]'"),
                ("confidence", "TEXT NOT NULL DEFAULT 'asserted'"),
                ("assertion_type", "TEXT NOT NULL DEFAULT 'user_statement'"),
            ):
                if col not in cols:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- Journal ----------
    def _journal(self, ns: str, atom_id: str, action: str,
                 before=None, after=None, actor: str = "", reason: str = "") -> None:
        self._conn.execute(
            "INSERT INTO journal(namespace, atom_id, action, before, after, actor, reason, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (ns, atom_id, action,
             json.dumps(before, ensure_ascii=False) if before else "",
             json.dumps(after, ensure_ascii=False) if after else "",
             actor, reason, _now()))

    def journal(self, namespace: str | None = None, limit: int = 20) -> list[dict]:
        sql = "SELECT * FROM journal"
        args: list = []
        if namespace:
            sql += " WHERE namespace=?"
            args.append(namespace)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [{
            "id": r["id"], "namespace": r["namespace"], "atom_id": r["atom_id"],
            "action": r["action"], "before": r["before"], "after": r["after"],
            "actor": r["actor"], "reason": r["reason"], "created_at": _iso(r["created_at"]),
        } for r in rows]

    # ---------- 候选 ----------
    def save_candidate(self, namespace: str, kind: str, topic: str, content: str,
                       scope: str = "", source: str = "", actor: str = "",
                       evidence_refs: list[str] | None = None,
                       confidence: str = "asserted",
                       assertion_type: str = "user_statement") -> tuple[str, bool]:
        """写入候选；返回 (候选ID, 是否新建)。相同内容不重复入队。"""
        kind = kind if kind in KINDS else "Fact"
        topic = _norm(topic)[:60] or _norm(content)[:20]
        content = _norm(content)[:500]
        scope = _norm(scope)[:200]
        ns = _norm(namespace)
        if not ns or not content:
            raise ValueError("namespace 和 content 不能为空")
        with self._lock:
            dup = self._conn.execute(
                "SELECT id FROM candidates WHERE namespace=? AND kind=? AND topic=?"
                " AND content=? AND status='pending' LIMIT 1",
                (ns, kind, topic, content)).fetchone()
            if dup:
                return dup["id"], False
            cid = uuid.uuid4().hex[:12]
            self._conn.execute(
                "INSERT INTO candidates(id, namespace, kind, topic, content, scope, source,"
                " status, created_by, created_at, evidence_refs, confidence, assertion_type)"
                " VALUES(?,?,?,?,?,?,?, 'pending', ?, ?, ?, ?, ?)",
                (cid, ns, kind, topic, content, scope, source, actor, _now(),
                 json.dumps(list(evidence_refs or []), ensure_ascii=False),
                 confidence, assertion_type))
            self._journal(ns, cid, "candidate_create", after={
                "kind": kind, "topic": topic, "content": content, "scope": scope,
            }, actor=actor)
            self._conn.commit()
        return cid, True

    def candidates(self, namespace: str | None = None,
                   status: str = "pending", limit: int = 20) -> list[dict]:
        sql = "SELECT * FROM candidates"
        where, args = [], []
        if namespace:
            where.append("namespace=?")
            args.append(namespace)
        if status:
            where.append("status=?")
            args.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at ASC LIMIT ?"
        args.append(max(1, min(int(limit), 100)))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [{
            "id": r["id"], "namespace": r["namespace"], "kind": r["kind"],
            "topic": r["topic"], "content": r["content"], "scope": r["scope"],
            "source": r["source"], "status": r["status"], "created_by": r["created_by"],
            "created_at": _iso(r["created_at"]),
        } for r in rows]

    def _candidate(self, cid: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()

    def approve(self, cid: str, actor: str = "", reason: str = "") -> tuple[bool, str]:
        """审核通过：同名 topic 的旧 Atom 标记为已替代，新 Atom 生效"""
        with self._lock:
            cand = self._candidate(cid)
            if not cand:
                return False, f"候选 {cid} 不存在"
            if cand["status"] != "pending":
                return False, f"候选 {cid} 已是「{STATUS_CN.get(cand['status'], cand['status'])}」状态"
            ns, kind, topic = cand["namespace"], cand["kind"], cand["topic"]
            old = self._conn.execute(
                "SELECT * FROM atoms WHERE namespace=? AND kind=? AND topic=?"
                " AND status='active' ORDER BY updated_at DESC LIMIT 1",
                (ns, kind, topic)).fetchone()
            if old and _norm(old["content"]) == _norm(cand["content"]) \
                    and _norm(old["scope"]) == _norm(cand["scope"]):
                self._conn.execute(
                    "UPDATE candidates SET status='approved', reviewed_by=?, reviewed_at=?,"
                    " reason=? WHERE id=?",
                    (actor, _now(), reason or "与现有记忆一致", cid))
                self._journal(ns, old["id"], "approve_duplicate", actor=actor,
                              reason=reason or "内容一致，未重复创建")
                self._conn.commit()
                return True, f"与现有记忆一致，未重复创建（atom={old['id']}）"
            new_id = uuid.uuid4().hex[:12]
            if old:
                self._conn.execute(
                    "UPDATE atoms SET status='superseded', superseded_by=?, updated_at=? WHERE id=?",
                    (new_id, _now(), old["id"]))
                self._journal(ns, old["id"], "supersede", before=_row_atom(old),
                              after={"superseded_by": new_id, "replacement": cand["content"]},
                              actor=actor, reason=reason or "新旧结论冲突，旧结论标记为已替代")
            self._conn.execute(
                "INSERT INTO atoms(id, namespace, kind, topic, content, scope, source, status,"
                " created_by, created_at, updated_at, evidence_refs, confidence, assertion_type)"
                " VALUES(?,?,?,?,?,?,?, 'active', ?, ?, ?, ?, ?, ?)",
                (new_id, ns, kind, topic, cand["content"], cand["scope"], cand["source"],
                 cand["created_by"], _now(), _now(),
                 cand["evidence_refs"] if "evidence_refs" in cand.keys() else "[]",
                 cand["confidence"] if "confidence" in cand.keys() else "asserted",
                 cand["assertion_type"] if "assertion_type" in cand.keys() else "user_statement"))
            self._conn.execute(
                "UPDATE candidates SET status='approved', reviewed_by=?, reviewed_at=?, reason=?"
                " WHERE id=?", (actor, _now(), reason, cid))
            self._journal(ns, new_id, "approve", after={
                "kind": kind, "topic": topic, "content": cand["content"], "scope": cand["scope"],
            }, actor=actor, reason=reason)
            self._conn.commit()
        return True, f"已生效（atom={new_id}）" + ("，旧结论已标记为已替代" if old else "")

    def reject(self, cid: str, actor: str = "", reason: str = "") -> tuple[bool, str]:
        with self._lock:
            cand = self._candidate(cid)
            if not cand:
                return False, f"候选 {cid} 不存在"
            if cand["status"] != "pending":
                return False, f"候选 {cid} 已是「{STATUS_CN.get(cand['status'], cand['status'])}」状态"
            self._conn.execute(
                "UPDATE candidates SET status='rejected', reviewed_by=?, reviewed_at=?, reason=?"
                " WHERE id=?", (actor, _now(), reason, cid))
            self._journal(cand["namespace"], cid, "reject", before={
                "kind": cand["kind"], "topic": cand["topic"], "content": cand["content"],
            }, actor=actor, reason=reason)
            self._conn.commit()
        return True, f"已拒绝候选 {cid}"

    # ---------- 召回 ----------
    def recall(self, namespace: str, query: str = "", limit: int = 5,
               kind: str | None = None) -> list[dict]:
        """召回已生效 Atom：有 query 时按 2-gram 相关度排序，否则按更新时间倒序"""
        if not namespace:
            return []
        sql = "SELECT * FROM atoms WHERE namespace=? AND status='active'"
        args: list = [namespace]
        if kind in KINDS:
            sql += " AND kind=?"
            args.append(kind)
        sql += " ORDER BY updated_at DESC LIMIT 200"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        atoms = [_row_atom(r) for r in rows]
        q = _norm(query)
        if q:
            q_grams = _bigrams(q)
            scored = []
            for a in atoms:
                grams = _bigrams(a["topic"] + " " + a["content"] + " " + a["scope"])
                overlap = len(q_grams & grams)
                if overlap:
                    scored.append((overlap, a["updated_at"], a))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            atoms = [x[2] for x in scored]
        return atoms[:max(1, min(int(limit), 20))]

    def atoms(self, namespace: str | None = None, status: str = "active",
              limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM atoms"
        where, args = [], []
        if namespace:
            where.append("namespace=?")
            args.append(namespace)
        if status:
            where.append("status=?")
            args.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [_row_atom(r) for r in rows]
