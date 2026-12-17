# -*- coding: utf-8 -*-
"""P0 记忆召回升级：FTS5/BM25 + embedding + 时间近因 + RRF + 延迟观测。"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import embeddings  # noqa: E402
from app.agent_core import memory_retrieval as mr  # noqa: E402
from app.agent_core.memory_router import MemoryRouter  # noqa: E402
from app.memory.memory_store import MemoryStore  # noqa: E402


class _TempStore:
    def __enter__(self) -> MemoryStore:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(str(Path(self.tmp.name) / "memory.sqlite"))
        return self.store

    def __exit__(self, *_args) -> None:
        self.store.close()
        self.tmp.cleanup()


def _approve(store: MemoryStore, ns: str, topic: str, content: str,
             **kwargs) -> str:
    cid, _ = store.save_candidate(
        ns, kwargs.pop("kind", "Fact"), topic, content,
        anchor=content, **kwargs)
    ok, msg = store.approve(cid, actor="admin")
    assert ok, msg
    match = re.search(r"atom=([0-9A-Za-z]+)", msg)
    assert match, msg
    return match.group(1)


class TestPureRetrieval(unittest.TestCase):
    def test_tokenize_keeps_short_tokens_and_chinese_bigrams(self) -> None:
        tokens = mr.tokenize("负责人AI")
        self.assertIn("负责", tokens)
        self.assertIn("责人", tokens)
        self.assertIn("ai", tokens)

    def test_bm25_ranks_relevant_docs_and_skips_unrelated(self) -> None:
        docs = {
            "a": "负责人：人员甲",
            "b": "周五下午发版",
            "c": "负责人变更流程",
        }
        ranked = mr.bm25_rank("负责人", docs)
        self.assertIn("a", ranked)
        self.assertIn("c", ranked)
        self.assertNotIn("b", ranked)
        # 2 字查询也要能命中（短词走 bigram BM25）
        self.assertIn("b", mr.bm25_rank("发版", docs))

    def test_rrf_fuses_rankings_and_prefers_multi_route_hits(self) -> None:
        scores = mr.rrf_fuse(
            {"bm25": ["a", "b"], "embedding": ["c", "b"]},
            weights={"bm25": 1.0, "embedding": 1.0},
            k=60,
        )
        self.assertGreater(scores["b"], scores["a"])
        self.assertGreater(scores["b"], scores["c"])
        self.assertAlmostEqual(scores["a"], scores["c"])

    def test_temporal_rank_prefers_newer_and_penalizes_stale(self) -> None:
        now = 1_700_000_000.0
        items = [
            {"id": "old", "updated_at_ts": now - 120 * 86400, "salience": 0.5,
             "confidence": "asserted", "access_count": 0, "dream_state": "none"},
            {"id": "new", "updated_at_ts": now - 86400, "salience": 0.5,
             "confidence": "asserted", "access_count": 0, "dream_state": "none"},
            {"id": "stale", "updated_at_ts": now, "salience": 0.5,
             "confidence": "asserted", "access_count": 0, "dream_state": "stale"},
        ]
        ranked = mr.temporal_rank(items, now=now)
        self.assertIn("new", ranked)
        self.assertLess(ranked.index("new"), ranked.index("old"))
        self.assertLess(ranked.index("new"), ranked.index("stale"))


class TestHybridRecall(unittest.TestCase):
    def test_fts5_keyword_route_and_short_query_fallback(self) -> None:
        env = {"MEMORY_EMBEDDING": "0"}
        with patch.dict(os.environ, env, clear=False), _TempStore() as store:
            _approve(store, "ns", "负责人", "负责人：人员甲")
            _approve(store, "ns", "天气", "深圳天气很热")
            stats: dict = {}
            hits = store.recall("ns", "负责人", limit=3, stats=stats)
            self.assertTrue(hits)
            self.assertIn("负责人", hits[0]["content"])
            self.assertEqual(stats.get("keyword_backend"), "fts5")
            self.assertGreaterEqual(stats.get("routes", {}).get("bm25", 0), 1)
            self.assertIn("temporal", stats.get("routes", {}))

            stats2: dict = {}
            hits2 = store.recall("ns", "天气", limit=3, stats=stats2)
            self.assertTrue(any("天气" in h["content"] for h in hits2))
            self.assertEqual(stats2.get("keyword_backend"), "python_bm25")

    def test_namespace_isolation_and_valid_until_filter(self) -> None:
        with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False), \
                _TempStore() as store:
            _approve(store, "ns-a", "负责人", "负责人：甲")
            _approve(store, "ns-b", "负责人", "负责人：乙")
            expired = _approve(store, "ns-a", "过期约定", "过期约定内容")
            store.set_valid_until(expired, time.time() - 10, actor="admin")
            hits = store.recall("ns-a", "负责人", limit=5)
            self.assertEqual(len(hits), 1)
            self.assertIn("甲", hits[0]["content"])
            self.assertEqual(store.recall("ns-a", "过期约定", limit=5), [])

    def test_embedding_route_recalls_paraphrase_without_keyword_overlap(self) -> None:
        vectors = {
            "上线前要做什么准备": (1.0, 0.0),
            "发布流程：接口发布需要提前一天在群里通知": (0.99, 0.1),
            "周五下午三点开周会": (0.0, 1.0),
        }

        def fake_embed(texts):
            out = []
            for text in texts:
                s = str(text)
                vec = (0.0, 0.0)
                for key, value in vectors.items():
                    if s == key or key in s:
                        vec = value
                        break
                out.append(vec)
            return out

        env = {
            "MEMORY_EMBEDDING": "1",
            "MEMORY_SEMANTIC_MIN": "0.5",
        }
        with patch.dict(os.environ, env, clear=False), _TempStore() as store, \
                patch.object(embeddings, "embed", side_effect=fake_embed):
            _approve(store, "ns", "发布流程", "发布流程：接口发布需要提前一天在群里通知")
            _approve(store, "ns", "周会", "周五下午三点开周会")
            stats: dict = {}
            hits = store.recall("ns", "上线前要做什么准备", limit=5, stats=stats)
            self.assertTrue(hits)
            self.assertIn("发布流程", hits[0]["content"])
            self.assertEqual(stats.get("embedding_backend"), "active")
            self.assertGreaterEqual(stats.get("routes", {}).get("embedding", 0), 1)

            # 显式关闭后，无关键词重叠的问题不返回无关记忆
            with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False):
                stats_off: dict = {}
                off_hits = store.recall(
                    "ns", "上线前要做什么准备", limit=5, stats=stats_off)
            self.assertEqual(off_hits, [])
            self.assertEqual(stats_off.get("embedding_backend"), "disabled")

    def test_recency_breaks_tie_between_same_keyword_hits(self) -> None:
        with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False), \
                _TempStore() as store:
            old_id = _approve(store, "ns", "旧口径", "报销流程：旧版本审批")
            new_id = _approve(store, "ns", "新口径", "报销流程：新版本审批")
            old_ts = time.time() - 90 * 86400
            store._conn.execute(
                "UPDATE atoms SET updated_at=? WHERE id=?", (old_ts, old_id))
            store._conn.commit()
            hits = store.recall("ns", "报销流程", limit=5)
            ids = [h["id"] for h in hits]
            self.assertIn(new_id, ids)
            self.assertIn(old_id, ids)
            self.assertLess(ids.index(new_id), ids.index(old_id))

    def test_fts_unavailable_falls_back_to_python_bm25(self) -> None:
        with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False), \
                _TempStore() as store:
            _approve(store, "ns", "负责人", "负责人：人员甲")
            store._fts_available = False
            stats: dict = {}
            hits = store.recall("ns", "负责人", limit=3, stats=stats)
            self.assertTrue(hits)
            self.assertIn("负责人", hits[0]["content"])
            self.assertEqual(stats.get("keyword_backend"), "python_bm25")

    def test_existing_atoms_rebuilt_into_fts_on_open(self) -> None:
        with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False):
            with tempfile.TemporaryDirectory() as td:
                db_path = str(Path(td) / "memory.sqlite")
                store = MemoryStore(db_path)
                try:
                    _approve(store, "ns", "负责人", "负责人：人员甲")
                finally:
                    store.close()
                # 模拟旧库：没有 FTS 索引表与触发器，只有 atoms 数据
                conn = sqlite3.connect(db_path)
                try:
                    for trigger in ("atoms_fts_ai", "atoms_fts_ad", "atoms_fts_au"):
                        conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
                    conn.execute("DROP TABLE IF EXISTS atoms_fts")
                    conn.commit()
                finally:
                    conn.close()
                reopened = MemoryStore(db_path)
                try:
                    stats: dict = {}
                    hits = reopened.recall("ns", "负责人", limit=3, stats=stats)
                    self.assertTrue(hits)
                    self.assertEqual(stats.get("keyword_backend"), "fts5")
                    self.assertEqual(hits[0]["content"], "负责人：人员甲")
                finally:
                    reopened.close()

    def test_latency_stats_and_router_observation(self) -> None:
        with patch.dict(os.environ, {"MEMORY_EMBEDDING": "0"}, clear=False), \
                _TempStore() as store:
            _approve(store, "ns", "负责人", "负责人：人员甲")
            stats: dict = {}
            store.recall("ns", "负责人", limit=3, stats=stats)
            self.assertIn("latency_ms", stats)
            self.assertGreaterEqual(stats["latency_ms"], 0)
            self.assertGreater(stats.get("returned", 0), 0)
            self.assertTrue(store.last_recall_stats().get("latency_ms") is not None)

            router = MemoryRouter(store)
            with patch("app.agent_core.memory_router.emit") as emit:
                router.recall_layers("ns", "负责人")
            emit.assert_called_once()
            payload = emit.call_args.kwargs
            self.assertIn("latency_ms", payload)
            self.assertGreaterEqual(payload["latency_ms"], 0)


if __name__ == "__main__":
    unittest.main()
