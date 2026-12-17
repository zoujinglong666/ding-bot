# -*- coding: utf-8 -*-
"""群级长期记忆（P1/P2）：Atom 存储与召回 + 候选审核 + Journal 审计。

借鉴 Octop Memory 的核心思路，但只保留本项目需要的部分：
- 写入先进候选（Candidate），管理员审核后才成为正式记忆（Atom）
- 新旧结论冲突不静默删除：旧条目标记 superseded，并写 Journal 留痕
- 召回只返回已生效 Atom，原始对话证据不自动进 prompt

零第三方依赖：标准库 sqlite3 + JSON。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from app.agent_core import memory_retrieval as mr
from app.agent_core.memory_guard import MemoryGuardResult, check_memory_write
from app.agent_core.state_paths import state_path

JsonDict = dict[str, object]

KINDS = ("Fact", "Preference", "Decision", "Task")


class MemoryGuardError(Exception):
    """写入被门禁拒绝；调用方据此向用户说明原因，不自行判门禁。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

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
    assertion_type TEXT NOT NULL DEFAULT 'user_statement',
    source_kind TEXT NOT NULL DEFAULT 'user_statement',
    salience REAL NOT NULL DEFAULT 0.5,
    access_count INTEGER NOT NULL DEFAULT 0,
    last_accessed_at REAL NOT NULL DEFAULT 0,
    verified_at REAL NOT NULL DEFAULT 0,
    dream_state TEXT NOT NULL DEFAULT 'none',
    valid_until REAL NOT NULL DEFAULT 0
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
    assertion_type TEXT NOT NULL DEFAULT 'user_statement',
    source_kind TEXT NOT NULL DEFAULT 'user_statement',
    salience REAL NOT NULL DEFAULT 0.5,
    valid_until REAL NOT NULL DEFAULT 0,
    anchor TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '[]'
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

-- 情景记忆：原始 transcript 中有价值的事件，由 dreaming 从 journal 抽取。
CREATE TABLE IF NOT EXISTS episodes(
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'event',
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    salience REAL NOT NULL DEFAULT 0.5,
    source_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    access_count INTEGER NOT NULL DEFAULT 0,
    last_accessed_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_ns ON episodes(namespace, status, kind, created_at);

-- 程序性记忆：从反复出现的 failure/correction 中反思出的操作规则。
CREATE TABLE IF NOT EXISTS procedures(
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    trigger TEXT NOT NULL,
    rule TEXT NOT NULL,
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    source_kind TEXT NOT NULL DEFAULT 'dream_provisional',
    confidence TEXT NOT NULL DEFAULT 'provisional',
    status TEXT NOT NULL DEFAULT 'active',
    salience REAL NOT NULL DEFAULT 0.6,
    use_count INTEGER NOT NULL DEFAULT 0,
    verified_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_procedures_ns ON procedures(namespace, status, trigger);
"""

# FTS5 只作为 atoms 的检索索引（不改 atoms 表结构）；trigram 对中文连续文本友好。
# 若运行环境未编译 FTS5，初始化会捕获异常并自动回退 Python BM25。
_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(
    topic, content, scope,
    content='atoms', content_rowid='rowid', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS atoms_fts_ai AFTER INSERT ON atoms BEGIN
    INSERT INTO atoms_fts(rowid, topic, content, scope)
    VALUES (new.rowid, new.topic, new.content, new.scope);
END;
CREATE TRIGGER IF NOT EXISTS atoms_fts_ad AFTER DELETE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, topic, content, scope)
    VALUES ('delete', old.rowid, old.topic, old.content, old.scope);
END;
CREATE TRIGGER IF NOT EXISTS atoms_fts_au AFTER UPDATE OF topic, content, scope ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, topic, content, scope)
    VALUES ('delete', old.rowid, old.topic, old.content, old.scope);
    INSERT INTO atoms_fts(rowid, topic, content, scope)
    VALUES (new.rowid, new.topic, new.content, new.scope);
END;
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


_CONFIDENCE_WEIGHT = mr._CONFIDENCE_WEIGHT


def _confidence_weight(confidence: str) -> float:
    return mr.confidence_weight(confidence)


def _recency_score(ts: float, half_life_days: float = 30.0) -> float:
    """半衰期式近因：30 天前的记忆权重减半，避免旧记忆长期霸榜。"""
    return mr.recency_score(ts, half_life_days)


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


def _row_atom(row: sqlite3.Row) -> JsonDict:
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
        "updated_at_ts": float(row["updated_at"] or 0),
        "evidence_refs": _evidence_list(row),
        "confidence": _field(row, "confidence", "asserted"),
        "assertion_type": _field(row, "assertion_type", "user_statement"),
        "source_kind": _field(row, "source_kind", "user_statement"),
        "salience": float(_field(row, "salience", "0.5") or 0.5),
        "access_count": int(float(_field(row, "access_count", "0") or 0)),
        "last_accessed_at": float(_field(row, "last_accessed_at", "0") or 0),
        "verified_at": float(_field(row, "verified_at", "0") or 0),
        "dream_state": _field(row, "dream_state", "none"),
        "valid_until": float(_field(row, "valid_until", "0") or 0),
    }


class MemoryStore:
    """SQLite 长期记忆库：一个 namespace = 一个群/一个用户"""

    def __init__(self, db_path: str):
        self.db_path = str(db_path or state_path("memory.sqlite", "MEMORY_DB_PATH"))
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._fts_available = False
        self._last_recall_stats: JsonDict = {}
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            # 存量库迁移：旧库没有幻觉溯源字段，逐列补齐（SQLite 无 ADD COLUMN IF NOT EXISTS）
            self._migrate_grounding_columns()
            self._init_fts()
            self._conn.commit()

    def _init_fts(self) -> None:
        """创建/迁移 FTS5 检索索引；失败时静默降级为 Python BM25。"""
        try:
            existed = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='atoms_fts'"
            ).fetchone() is not None
            self._conn.executescript(_FTS_SCHEMA)
            atom_count = self._conn.execute("SELECT COUNT(*) FROM atoms").fetchone()[0]
            fts_count = self._conn.execute(
                "SELECT COUNT(*) FROM atoms_fts").fetchone()[0]
            if not existed or int(atom_count) != int(fts_count):
                # 存量库首次建索引（或索引漂移）：从 atoms 全量重建（external content 表）
                self._conn.execute("INSERT INTO atoms_fts(atoms_fts) VALUES('rebuild')")
            self._fts_available = True
        except sqlite3.Error as e:
            print(f"[MEMORY] FTS5 不可用，降级 Python BM25: {e}")
            self._fts_available = False

    def _migrate_grounding_columns(self) -> None:
        common = (
            ("evidence_refs", "TEXT NOT NULL DEFAULT '[]'"),
            ("confidence", "TEXT NOT NULL DEFAULT 'asserted'"),
            ("assertion_type", "TEXT NOT NULL DEFAULT 'user_statement'"),
            ("source_kind", "TEXT NOT NULL DEFAULT 'user_statement'"),
            ("salience", "REAL NOT NULL DEFAULT 0.5"),
            ("valid_until", "REAL NOT NULL DEFAULT 0"),
        )
        atom_only = (
            ("access_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_accessed_at", "REAL NOT NULL DEFAULT 0"),
            ("verified_at", "REAL NOT NULL DEFAULT 0"),
            ("dream_state", "TEXT NOT NULL DEFAULT 'none'"),
        )
        # 门禁溯源列：候选必须记住写入时的用户原话与工具证据，approve 时复核
        candidate_only = (
            ("anchor", "TEXT NOT NULL DEFAULT ''"),
            ("evidence_json", "TEXT NOT NULL DEFAULT '[]'"),
        )
        for table, columns in (("atoms", common + atom_only),
                               ("candidates", common + candidate_only)):
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in columns:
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

    def journal(self, namespace: str | None = None, limit: int = 20) -> list[JsonDict]:
        sql = "SELECT * FROM journal"
        args: list[object] = []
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
                       assertion_type: str = "user_statement",
                       source_kind: str = "user_statement",
                       salience: float = 0.5,
                       valid_until: float = 0,
                       anchor: str = "",
                       evidence: list[dict] | None = None) -> tuple[str, bool]:
        """写入候选；返回 (候选ID, 是否新建)。相同内容不重复入队。

        写入门禁只在 store 层裁决：任何调用方（reply_bot / memory_cli /
        memory_router / 直接调用）都必须提供 anchor 与 evidence，未锚定即拒绝。
        """
        kind = kind if kind in KINDS else "Fact"
        topic = _norm(topic)[:60] or _norm(content)[:20]
        content = _norm(content)[:500]
        scope = _norm(scope)[:200]
        ns = _norm(namespace)
        if not ns or not content:
            raise ValueError("namespace 和 content 不能为空")
        verdict: MemoryGuardResult = check_memory_write(
            content, kind, anchor, evidence)
        if not verdict.allowed:
            raise MemoryGuardError(verdict.reason)
        # 门禁结果唯一来源：覆盖调用方传入的溯源字段，避免门禁与字段值各判各的。
        evidence_refs = verdict.evidence_refs
        confidence = verdict.confidence
        assertion_type = verdict.assertion_type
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
                " status, created_by, created_at, evidence_refs, confidence, assertion_type,"
                " source_kind, salience, valid_until, anchor, evidence_json)"
                " VALUES(?,?,?,?,?,?,?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, ns, kind, topic, content, scope, source, actor, _now(),
                 json.dumps(list(evidence_refs or []), ensure_ascii=False),
                 confidence, assertion_type, source_kind, float(salience), float(valid_until),
                 str(anchor or ""), json.dumps(list(evidence or []), ensure_ascii=False)))
            self._journal(ns, cid, "candidate_create", after={
                "kind": kind, "topic": topic, "content": content, "scope": scope,
            }, actor=actor)
            self._conn.commit()
        return cid, True

    def candidates(self, namespace: str | None = None,
                   status: str = "pending", limit: int = 20) -> list[JsonDict]:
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
        """审核通过：同名 topic 的旧 Atom 标记为已替代，新 Atom 生效。

        与 save_candidate 共用同一个门禁：生效前按候选保存的锚点/证据复核，
        防止绕过写入校验的旧条目或被改坏的内容混进长期记忆。
        """
        with self._lock:
            cand = self._candidate(cid)
            if not cand:
                return False, f"候选 {cid} 不存在"
            anchor = str(_field(cand, "anchor", "") or "")
            try:
                evidence = json.loads(str(_field(cand, "evidence_json", "[]") or "[]"))
            except (TypeError, ValueError):
                evidence = []
            verdict = check_memory_write(
                str(cand["content"] or ""), str(cand["kind"] or ""), anchor, evidence)
            if not verdict.allowed:
                return False, f"记忆写入门禁拒绝：{verdict.reason}"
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
                " created_by, created_at, updated_at, evidence_refs, confidence, assertion_type,"
                " source_kind, salience, valid_until)"
                " VALUES(?,?,?,?,?,?,?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id, ns, kind, topic, cand["content"], cand["scope"], cand["source"],
                 cand["created_by"], _now(), _now(),
                 cand["evidence_refs"] if "evidence_refs" in cand.keys() else "[]",
                 cand["confidence"] if "confidence" in cand.keys() else "asserted",
                 cand["assertion_type"] if "assertion_type" in cand.keys() else "user_statement",
                 _field(cand, "source_kind", "user_statement"),
                 float(_field(cand, "salience", "0.5") or 0.5),
                 float(_field(cand, "valid_until", "0") or 0)))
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
    def _fts_keyword_ranking(self, namespace: str, query: str,
                             kind: str | None, now: float) -> list[str] | None:
        """FTS5 trigram 关键词召回；无可用三元组或异常时返回 None 触发降级。"""
        terms = mr.fts_trigrams(query)
        if not terms:
            return None
        match_expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
        sql = ("SELECT a.id AS id FROM atoms_fts JOIN atoms a"
               " ON a.rowid = atoms_fts.rowid"
               " WHERE atoms_fts MATCH ? AND a.namespace=? AND a.status='active'"
               " AND (a.valid_until=0 OR a.valid_until>?)")
        args: list[object] = [match_expr, namespace, now]
        if kind in KINDS:
            sql += " AND a.kind=?"
            args.append(kind)
        sql += " ORDER BY bm25(atoms_fts), a.updated_at DESC, a.id"
        try:
            rows = self._conn.execute(sql, args).fetchall()
        except sqlite3.Error as e:
            print(f"[MEMORY] FTS5 查询失败，降级 Python BM25: {e}")
            self._fts_available = False
            return None
        return [str(r["id"]) for r in rows]

    def recall(self, namespace: str, query: str = "", limit: int = 5,
               kind: str | None = None, stats: dict | None = None) -> list[JsonDict]:
        """召回已生效 Atom：关键词（FTS5/BM25）+ embedding + 时间/近因，RRF 融合。

        `stats` 可选：回填本次召回的路线命中数、后端与耗时，供观测使用；
        `last_recall_stats()` 读取最近一次统计。
        """
        started = time.perf_counter()
        now = _now()
        if not namespace:
            result_stats: JsonDict = {
                "latency_ms": 0.0, "returned": 0, "keyword_backend": "none",
                "embedding_backend": "disabled", "routes": {},
            }
            self._record_recall_stats(result_stats, stats)
            return []
        sql = ("SELECT * FROM atoms WHERE namespace=? AND status='active'"
               " AND (valid_until=0 OR valid_until>?)")
        args: list[object] = [namespace, now]
        if kind in KINDS:
            sql += " AND kind=?"
            args.append(kind)
        # 全量打分，最后才按 limit 截断，避免 LIMIT 200 漏掉老的高相关条目。
        sql += " ORDER BY updated_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        atoms = [_row_atom(r) for r in rows]
        by_id = {str(a["id"]): a for a in atoms}
        q = _norm(query)
        rankings: dict[str, list[str]] = {}
        keyword_backend = "none"
        embedding_backend = "disabled"

        if q:
            # 路线 1：关键词 BM25（长查询/长词走 FTS5 trigram，短查询回退 Python BM25）
            fts_ids = None
            if self._fts_available:
                with self._lock:
                    fts_ids = self._fts_keyword_ranking(namespace, q, kind, now)
            if fts_ids:
                rankings["bm25"] = [i for i in fts_ids if i in by_id]
                keyword_backend = "fts5"
            else:
                docs = {
                    str(a["id"]): (
                        f"{a.get('topic') or ''} {a.get('content') or ''}"
                        f" {a.get('scope') or ''}"
                    )
                    for a in atoms
                }
                bm_scores = mr.bm25_scores(q, docs)
                ranked_ids = sorted(
                    bm_scores,
                    key=lambda i: (
                        -bm_scores[i],
                        -float(by_id[i].get("updated_at_ts") or 0),
                        i,
                    ),
                )
                if ranked_ids:
                    rankings["bm25"] = ranked_ids
                keyword_backend = "python_bm25"

            # 路线 2：可选语义相似（MEMORY_EMBEDDING=1）；失败静默降级，不影响主链路。
            if os.getenv("MEMORY_EMBEDDING", "0") == "1":
                try:
                    from app.agent_core import embeddings
                    texts = [query] + [
                        str(a.get("topic") or "") + " " + str(a.get("content") or "")
                        for a in atoms
                    ]
                    vecs = embeddings.embed(texts) if atoms else []
                    if vecs and len(vecs) == len(texts):
                        try:
                            min_sim = float(
                                os.getenv("MEMORY_SEMANTIC_MIN", "0.5") or 0.5)
                        except (TypeError, ValueError):
                            min_sim = 0.5
                        sim_hits: list[tuple[float, str]] = []
                        for a, vec in zip(atoms, vecs[1:], strict=False):
                            sim = embeddings.cosine(vecs[0], vec)
                            if sim >= min_sim:
                                sim_hits.append((sim, str(a["id"])))
                        sim_hits.sort(key=lambda x: (-x[0], x[1]))
                        if sim_hits:
                            rankings["embedding"] = [i for _, i in sim_hits]
                        embedding_backend = "active"
                    else:
                        embedding_backend = "unavailable"
                except Exception as e:
                    print(f"[MEMORY] embedding 召回降级: {type(e).__name__}")
                    embedding_backend = "failed"

            # 候选集合 = 任一召回路线命中 + 已确认（validated）记忆（保留旧语义）
            candidate_ids: set[str] = set()
            for ranked in rankings.values():
                candidate_ids.update(ranked)
            for a in atoms:
                if a.get("dream_state") == "validated":
                    candidate_ids.add(str(a["id"]))
        else:
            # 无查询词时按时间/显著性排序全部生效记忆（与旧行为一致）
            candidate_ids = set(by_id.keys())

        # 路线 3：时间/近因在候选集合内排序；对 stale 降权但不隐藏
        cand_atoms = [by_id[i] for i in candidate_ids if i in by_id]
        temporal_order = mr.temporal_rank(cand_atoms, now=now)
        if temporal_order:
            rankings["temporal"] = temporal_order

        # RRF 融合：关键词与语义为主，时间/近因作稳定次序与降权，不再硬拼量纲
        fused = mr.rrf_fuse(
            rankings,
            weights={"bm25": 1.0, "embedding": 0.8, "temporal": 0.35},
        )
        temporal_pos = {item_id: idx for idx, item_id in enumerate(temporal_order)}
        scored: list[tuple[float, JsonDict]] = []
        for atom_id in candidate_ids:
            atom = by_id.get(atom_id)
            if atom is None:
                continue
            if q and atom_id not in fused:
                continue
            fused_score = fused.get(atom_id, 0.0)
            if atom.get("dream_state") == "stale":
                fused_score *= mr.STALE_PENALTY
            scored.append((fused_score, atom))
        scored.sort(key=lambda x: (
            -x[0],
            temporal_pos.get(str(x[1]["id"]), 10 ** 9),
            str(x[1]["id"]),
        ))
        picked = [a for _, a in scored[:max(1, min(int(limit), 20))]]
        if picked:
            with self._lock:
                for a in picked:
                    a["access_count"] = int(float(str(a.get("access_count") or "0"))) + 1
                    a["last_accessed_at"] = now
                    self._conn.execute(
                        "UPDATE atoms SET access_count=?, last_accessed_at=? WHERE id=?",
                        (a["access_count"], now, a["id"]))
                self._conn.commit()
        result_stats = {
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "namespace": namespace,
            "query_len": len(q),
            "candidates": len(atoms),
            "returned": len(picked),
            "keyword_backend": keyword_backend,
            "embedding_backend": embedding_backend,
            "routes": {name: len(ids) for name, ids in rankings.items()},
        }
        self._record_recall_stats(result_stats, stats)
        return picked

    def _record_recall_stats(self, result_stats: JsonDict,
                             stats: dict | None) -> None:
        with self._lock:
            self._last_recall_stats = dict(result_stats)
        if stats is not None:
            stats.clear()
            stats.update(result_stats)

    def last_recall_stats(self) -> JsonDict:
        """最近一次 recall 的观测统计（含 latency_ms / 各路线命中数）。"""
        with self._lock:
            return dict(self._last_recall_stats)

    def atoms(self, namespace: str | None = None, status: str = "active",
              limit: int = 50) -> list[JsonDict]:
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

    # ---------- 情景记忆（episodic） ----------
    def save_episode(self, namespace: str, kind: str, summary: str,
                     detail: JsonDict | None = None,
                     evidence_refs: list[str] | None = None,
                     salience: float = 0.5, actor: str = "",
                     source_ref: str = "") -> str:
        """保存一条值得未来回看的情节；dreaming 负责从 journal 抽取。"""
        ns = _norm(namespace)
        summary = _norm(summary)[:500]
        if not ns or not summary:
            raise ValueError("namespace 和 summary 不能为空")
        eid = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO episodes(id, namespace, actor, kind, summary, detail,"
                " evidence_refs, salience, source_ref, status, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,'active',?)",
                (eid, ns, _norm(actor)[:80], _norm(kind)[:32] or "event", summary,
                 json.dumps(detail or {}, ensure_ascii=False),
                 json.dumps(list(evidence_refs or []), ensure_ascii=False),
                 float(salience), _norm(source_ref)[:120], _now()))
            self._journal(ns, eid, "episode_save",
                          after={"kind": kind, "summary": summary}, actor=actor,
                          reason="dreaming 从 transcript 抽取的显著事件")
            self._conn.commit()
        return eid

    def recall_episodes(self, namespace: str, query: str = "",
                        kinds: list[str] | None = None, actor: str = "",
                        since: float = 0, limit: int = 5) -> list[JsonDict]:
        if not namespace:
            return []
        sql = "SELECT * FROM episodes WHERE namespace=? AND status='active'"
        args: list[object] = [namespace]
        if since:
            sql += " AND created_at>=?"
            args.append(float(since))
        if actor:
            sql += " AND actor=?"
            args.append(actor)
        if kinds:
            marks = ",".join("?" for _ in kinds)
            sql += f" AND kind IN ({marks})"
            args.extend(str(k) for k in kinds)
        sql += " ORDER BY created_at DESC LIMIT 100"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        q_grams = _bigrams(_norm(query))
        scored: list[tuple[float, JsonDict]] = []
        for r in rows:
            ep: JsonDict = {
                "id": r["id"], "namespace": r["namespace"], "actor": r["actor"],
                "kind": r["kind"], "summary": r["summary"], "detail": r["detail"],
                "evidence_refs": _evidence_list(r),
                "salience": float(r["salience"] or 0.5),
                "source_ref": r["source_ref"], "created_at": _iso(r["created_at"]),
            }
            overlap = len(q_grams & _bigrams(str(ep.get("summary") or ""))) if q_grams else 0
            score = (overlap + float(str(ep.get("salience") or 0))
                     + _recency_score(float(str(r["created_at"] or 0))) * 0.3)
            scored.append((score, ep))
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [ep for _, ep in scored[:max(1, min(int(limit), 20))]]
        if picked:
            with self._lock:
                for ep in picked:
                    self._conn.execute(
                        "UPDATE episodes SET access_count=access_count+1, last_accessed_at=? "
                        "WHERE id=?", (_now(), ep["id"]))
                self._conn.commit()
        return picked

    # ---------- 程序性记忆（procedural） ----------
    def save_procedure(self, namespace: str, trigger: str, rule: str,
                       evidence_refs: list[str] | None = None,
                       source_kind: str = "dream_provisional",
                       salience: float = 0.6, actor: str = "") -> str:
        ns, trigger, rule = _norm(namespace), _norm(trigger)[:120], _norm(rule)[:500]
        if not ns or not trigger or not rule:
            raise ValueError("namespace/trigger/rule 不能为空")
        pid = uuid.uuid4().hex[:12]
        confidence = "verified" if source_kind == "admin" else "provisional"
        with self._lock:
            dup = self._conn.execute(
                "SELECT id FROM procedures WHERE namespace=? AND trigger=? AND rule=?"
                " AND status='active' LIMIT 1", (ns, trigger, rule)).fetchone()
            if dup:
                return dup["id"]
            self._conn.execute(
                "INSERT INTO procedures(id, namespace, trigger, rule, evidence_refs,"
                " source_kind, confidence, status, salience, created_at)"
                " VALUES(?,?,?,?,?,?,?,'active',?,?)",
                (pid, ns, trigger, rule,
                 json.dumps(list(evidence_refs or []), ensure_ascii=False),
                 source_kind, confidence, float(salience), _now()))
            self._journal(ns, pid, "procedure_save",
                          after={"trigger": trigger, "rule": rule}, actor=actor,
                          reason=source_kind)
            self._conn.commit()
        return pid

    def recall_procedures(self, namespace: str, query: str = "",
                          limit: int = 3) -> list[JsonDict]:
        if not namespace:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM procedures WHERE namespace=? AND status='active'"
                " ORDER BY verified_at DESC, salience DESC, created_at DESC LIMIT 50",
                (namespace,)).fetchall()
        q_grams = _bigrams(_norm(query))
        scored: list[tuple[float, JsonDict]] = []
        for r in rows:
            item: JsonDict = {
                "id": r["id"], "trigger": r["trigger"], "rule": r["rule"],
                "confidence": r["confidence"], "source_kind": r["source_kind"],
                "evidence_refs": _evidence_list(r),
            }
            overlap = len(q_grams & _bigrams(r["trigger"] + " " + r["rule"]))
            weight = 1.2 if r["confidence"] == "verified" else 0.6
            scored.append((overlap + weight + float(str(r["salience"] or 0)), item))
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [item for _, item in scored[:max(1, min(int(limit), 10))]]
        if picked:
            with self._lock:
                for item in picked:
                    self._conn.execute(
                        "UPDATE procedures SET use_count=use_count+1 WHERE id=?",
                        (item["id"],))
                self._conn.commit()
        return picked

    def verify_procedure(self, pid: str, actor: str = "") -> tuple[bool, str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM procedures WHERE id=?", (pid,)).fetchone()
            if not row:
                return False, f"程序性记忆 {pid} 不存在"
            self._conn.execute(
                "UPDATE procedures SET confidence='verified', source_kind='admin',"
                " verified_at=?, status='active' WHERE id=?", (_now(), pid))
            self._journal(row["namespace"], pid, "procedure_verify",
                          actor=actor, reason="管理员确认规则有效")
            self._conn.commit()
        return True, f"程序性记忆 {pid} 已验证"

    # ---------- 巩固 / 遗忘 ----------
    def set_atom_state(self, atom_id: str, dream_state: str,
                       actor: str = "dream", reason: str = "") -> bool:
        if dream_state not in {"none", "needs_review", "validated", "stale"}:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM atoms WHERE id=?", (atom_id,)).fetchone()
            if not row:
                return False
            self._conn.execute(
                "UPDATE atoms SET dream_state=? WHERE id=?", (dream_state, atom_id))
            self._journal(row["namespace"], atom_id, "dream_state",
                          before={"dream_state": row["dream_state"]},
                          after={"dream_state": dream_state},
                          actor=actor, reason=reason)
            self._conn.commit()
        return True

    def set_valid_until(self, atom_id: str, valid_until: float,
                        actor: str = "dream", reason: str = "") -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM atoms WHERE id=?", (atom_id,)).fetchone()
            if not row:
                return False
            self._conn.execute(
                "UPDATE atoms SET valid_until=? WHERE id=?", (float(valid_until), atom_id))
            self._journal(row["namespace"], atom_id, "dream_expiry",
                          after={"valid_until": valid_until}, actor=actor, reason=reason)
            self._conn.commit()
        return True

    def dedupe_atoms(self, namespace: str = "", actor: str = "dream") -> int:
        """同一 namespace+kind+topic 只保留最新生效条目，旧条目标记 superseded。"""
        sql = ("SELECT namespace, kind, topic, COUNT(*) c FROM atoms "
               "WHERE status='active'")
        args: list[object] = []
        if namespace:
            sql += " AND namespace=?"
            args.append(namespace)
        sql += " GROUP BY namespace, kind, topic HAVING c>1"
        with self._lock:
            groups = self._conn.execute(sql, args).fetchall()
            merged = 0
            for g in groups:
                rows = self._conn.execute(
                    "SELECT * FROM atoms WHERE namespace=? AND kind=? AND topic=?"
                    " AND status='active' ORDER BY updated_at DESC, created_at DESC",
                    (g["namespace"], g["kind"], g["topic"])).fetchall()
                keep = rows[0]
                for old in rows[1:]:
                    self._conn.execute(
                        "UPDATE atoms SET status='superseded', superseded_by=?, updated_at=? "
                        "WHERE id=?", (keep["id"], _now(), old["id"]))
                    self._journal(g["namespace"], old["id"], "dedupe",
                                  before=_row_atom(old),
                                  after={"superseded_by": keep["id"]},
                                  actor=actor, reason="dreaming 合并重复记忆")
                    merged += 1
            if merged:
                self._conn.commit()
        return merged

    def forget(self, kind: str, item_id: str, actor: str = "",
               reason: str = "") -> tuple[bool, str]:
        """软删除：保留审计与证据，不物理抹除事实源。"""
        table = {"atom": "atoms", "episode": "episodes", "procedure": "procedures"}.get(
            str(kind or "").lower())
        if not table:
            return False, "kind 只能是 atom/episode/procedure"
        with self._lock:
            row = self._conn.execute(
                f"SELECT namespace, status FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                return False, f"{kind} {item_id} 不存在"
            if row["status"] == "forgotten":
                return True, f"{kind} {item_id} 已处于遗忘状态"
            self._conn.execute(f"UPDATE {table} SET status='forgotten' WHERE id=?",
                               (item_id,))
            self._journal(row["namespace"], item_id, "forget",
                          before={"status": row["status"]},
                          after={"status": "forgotten"}, actor=actor,
                          reason=reason or "用户/管理员请求遗忘")
            self._conn.commit()
        return True, f"{kind} {item_id} 已软删除（审计保留）"

    def dream_watermark(self, namespace: str = "", journal_id: int = 0) -> int:
        """读取/更新 dreaming 处理到的 journal_events 水位。"""
        ns = _norm(namespace)
        if journal_id <= 0:
            rows = self.journal(ns or None, limit=200)
            for row in rows:
                if row["action"] != "dream_watermark":
                    continue
                try:
                    return int(json.loads(str(row.get("after") or "{}")).get("journal_id") or 0)
                except (json.JSONDecodeError, TypeError, ValueError):
                    return 0
            return 0
        self._journal(ns, "-", "dream_watermark",
                      after={"journal_id": int(journal_id)}, actor="dream",
                      reason="dreaming 已处理的 transcript 水位")
        with self._lock:
            self._conn.commit()
        return int(journal_id)

    def dream_atoms(self, namespace: str = "", limit: int = 500) -> list[JsonDict]:
        sql = "SELECT * FROM atoms WHERE status='active'"
        args: list[object] = []
        if namespace:
            sql += " AND namespace=?"
            args.append(namespace)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [_row_atom(r) for r in rows]
