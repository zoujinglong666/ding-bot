# -*- coding: utf-8 -*-
"""分层记忆系统回归：语义/情景/程序记忆、巩固、遗忘与路由。"""
from __future__ import annotations

import json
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

from app.agent_core import dreaming  # noqa: E402
from app.agent_core.dreaming import dream  # noqa: E402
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


class TestLayeredMemory(unittest.TestCase):
    def test_atom_metadata_and_recall_access(self) -> None:
        with _TempStore() as store:
            cid, created = store.save_candidate(
                "cid-test", "Fact", "负责人", "负责人：人员甲",
                source_kind="user_statement", salience=0.9,
                confidence="grounded", anchor="负责人：人员甲")
            self.assertTrue(created)
            ok, _ = store.approve(cid, actor="admin")
            self.assertTrue(ok)
            rows = store.recall("cid-test", "负责人")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["salience"], 0.9)
            self.assertEqual(rows[0]["access_count"], 1)
            self.assertGreater(rows[0]["last_accessed_at"], 0)

    def test_episode_and_procedure(self) -> None:
        with _TempStore() as store:
            eid = store.save_episode(
                "cid-test", "failure", "工具 build_status 失败",
                detail={"tool": "build_status"}, salience=0.8,
                source_ref="12", actor="dream")
            episodes = store.recall_episodes("cid-test", "build_status")
            self.assertEqual(episodes[0]["id"], eid)
            pid = store.save_procedure(
                "cid-test", "构建排障", "先核验工具结果再回答",
                evidence_refs=["12"], source_kind="dream_provisional")
            self.assertEqual(store.recall_procedures("cid-test")[0]["confidence"],
                             "provisional")
            ok, _ = store.verify_procedure(pid, actor="admin")
            self.assertTrue(ok)
            self.assertEqual(store.recall_procedures("cid-test")[0]["confidence"],
                             "verified")

    def test_dedupe_and_forget(self) -> None:
        with _TempStore() as store:
            now = time.time()
            for atom_id, content, ts in (("oldatom", "旧结论", now - 10),
                                         ("newatom", "新结论", now)):
                store._conn.execute(
                    "INSERT INTO atoms(id,namespace,kind,topic,content,scope,source,status,"
                    "created_by,created_at,updated_at) VALUES(?, 'cid-test','Fact',"
                    "'负责人',?,'','','active','admin',?,?)",
                    (atom_id, content, ts, ts))
            store._conn.commit()
            self.assertEqual(store.dedupe_atoms("cid-test"), 1)
            active = store.atoms("cid-test", "active")
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["content"], "新结论")
            ok, _ = store.forget("atom", active[0]["id"], actor="admin")
            self.assertTrue(ok)
            self.assertEqual(store.atoms("cid-test", "active"), [])

    def test_router_layers_and_audit(self) -> None:
        with _TempStore() as store:
            cid, _ = store.save_candidate("cid-test", "Fact", "口径", "群成员统计按本群口径",
                                          anchor="群成员统计按本群口径")
            store.approve(cid, actor="admin")
            store.save_episode("cid-test", "feedback", "用户纠正统计范围")
            router = MemoryRouter(store)
            with patch("app.agent_core.memory_router.emit") as emit:
                layers = router.recall_layers("cid-test", "统计范围")
            self.assertEqual(len(layers["atoms"]), 1)
            self.assertEqual(len(layers["episodes"]), 1)
            emit.assert_called_once()

    def test_dreaming_extracts_and_reflects(self) -> None:
        with _TempStore() as store, tempfile.TemporaryDirectory() as tmp:
            log_db = Path(tmp) / "agent_logs.sqlite"
            conn = sqlite3.connect(log_db)
            conn.execute(
                "CREATE TABLE journal_events(id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " ts TEXT, event TEXT, trace_id TEXT, payload TEXT)")
            for i in range(2):
                conn.execute(
                    "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
                    ("2026-12-06T10:00:00", "tool.failed", f"t{i}",
                     json.dumps({"chat_id": "cid-test", "tool": "build_status",
                                 "reason": "timeout"}, ensure_ascii=False)))
            conn.commit()
            conn.close()
            with patch.object(dreaming, "LOG_DB", log_db), \
                    patch.object(dreaming, "emit"):
                report = dream(store, "cid-test", max_events=50)
            self.assertEqual(report["episodes_saved"], 2)
            self.assertEqual(report["procedures_created"], 1)
            self.assertGreater(report["watermark"], 0)
            self.assertEqual(len(store.recall_episodes("cid-test")), 2)
            self.assertEqual(len(store.recall_procedures("cid-test")), 1)


if __name__ == "__main__":
    unittest.main()
