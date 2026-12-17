# -*- coding: utf-8 -*-
"""情感状态层单元测试：标准库 unittest，无第三方依赖。"""
import os
import tempfile
import unittest

from app.agent_core import affect


class AffectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_db = os.environ.get("AFFECT_DB")
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        handle.close()
        cls.tmp_db = handle.name
        os.environ["AFFECT_DB"] = cls.tmp_db

    @classmethod
    def tearDownClass(cls):
        if cls.original_db is None:
            os.environ.pop("AFFECT_DB", None)
        else:
            os.environ["AFFECT_DB"] = cls.original_db
        try:
            os.unlink(cls.tmp_db)
        except OSError:
            pass

    def setUp(self):
        with affect._LOCK, affect._connect() as conn:
            conn.execute("DELETE FROM affect_deltas")

    def test_decay_factor(self):
        self.assertAlmostEqual(affect.decay_factor(0, 100), 1.0)
        self.assertAlmostEqual(affect.decay_factor(100, 100), 0.5)
        self.assertAlmostEqual(affect.decay_factor(200, 100), 0.25)
        self.assertAlmostEqual(affect.decay_factor(-5, 100), 1.0)
        with self.assertRaises(ValueError):
            affect.decay_factor(10, 0)

    def test_baseline_state(self):
        state = affect.current_state("c-empty", now=1000)
        self.assertEqual(state["valence"], 0.0)
        self.assertEqual(state["arousal"], 0.3)
        self.assertEqual(state["tension"], 0.1)
        self.assertEqual(state["curiosity"], 0.4)
        self.assertEqual(state["grudge"], 0.0)

    def test_decay_over_time(self):
        t0 = 1_000_000.0
        affect.record_delta("c1", "valence", 0.8,
                            half_life_sec=100, ts=t0, source="test")
        self.assertAlmostEqual(affect.current_state("c1", now=t0)["valence"], 0.8)
        self.assertAlmostEqual(affect.current_state("c1", now=t0 + 100)["valence"], 0.4)
        self.assertAlmostEqual(affect.current_state("c1", now=t0 + 200)["valence"], 0.2)

    def test_multiple_deltas_sum_before_clamp(self):
        t0 = 1_000_000.0
        affect.record_delta("c1", "valence", 0.6, ts=t0, source="test")
        affect.record_delta("c1", "valence", 0.3, ts=t0 + 10, source="test")
        value = affect.current_state("c1", now=t0 + 10)["valence"]
        self.assertGreater(value, 0.8)
        self.assertLessEqual(value, 1.0)

    def test_clamp_bounds(self):
        t0 = 1_000_000.0
        affect.record_delta("c-up", "valence", 10.0, ts=t0, source="test")
        self.assertEqual(affect.current_state("c-up", now=t0)["valence"], 1.0)
        affect.record_delta("c-down", "valence", -10.0, ts=t0, source="test")
        self.assertEqual(affect.current_state("c-down", now=t0)["valence"], -1.0)
        affect.record_delta("c-arousal", "arousal", -2.0, ts=t0, source="test")
        self.assertEqual(affect.current_state("c-arousal", now=t0)["arousal"], 0.0)

    def test_chat_isolation(self):
        t0 = 1_000_000.0
        affect.record_delta("c1", "valence", 0.5, ts=t0, source="test")
        self.assertGreater(affect.current_state("c1", now=t0)["valence"], 0)
        self.assertEqual(affect.current_state("c2", now=t0)["valence"], 0.0)

    def test_person_affection_isolated(self):
        t0 = 1_000_000.0
        affect.record_delta("c1", "affection", 0.6, actor="张三", ts=t0, source="test")
        affect.record_delta("c1", "affection", -0.3, actor="李四", ts=t0, source="test")
        snap = affect.snapshot("c1", actors=["张三", "李四", "王五"], now=t0)
        self.assertAlmostEqual(snap["relations"]["张三"]["affection"], 0.6)
        self.assertAlmostEqual(snap["relations"]["李四"]["affection"], -0.3)
        self.assertNotIn("affection", snap["mood"])
        self.assertEqual(snap["relations"]["王五"]["affection"], 0.0)
        self.assertNotIn("王五", affect.snapshot("c1", actors=[], now=t0)["relations"])

    def test_apply_trigger_keeps_provenance(self):
        trigger = {
            "kind": "message", "source": "reply_bot", "chat_id": "c1",
            "actor": "张三", "salience": 0.5,
            "ts": "2026-12-04T15:00:00.000", "evidence": {"question_len": 12},
        }
        ids = affect.apply_trigger(
            trigger, {"valence": 0.3, "affection": 0.2}, actor="张三")
        self.assertEqual(len(ids), 2)
        rows = affect.recent_deltas("c1", limit=10)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["evidence"]["trigger_kind"], "message")
            self.assertEqual(row["evidence"]["trigger_source"], "reply_bot")
            self.assertEqual(row["evidence"]["trigger_evidence"]["question_len"], 12)

    def test_validation(self):
        with self.assertRaises(ValueError):
            affect.record_delta("c1", "bogus", 0.5)
        with self.assertRaises(ValueError):
            affect.record_delta("c1", "affection", 0.5)
        with self.assertRaises(ValueError):
            affect.record_delta("c1", "valence", 0.5, half_life_sec=0)
        with self.assertRaises(ValueError):
            affect.record_delta("c1", "valence", float("nan"))

    def test_clock_rollback_does_not_amplify(self):
        affect.record_delta("c1", "valence", 0.5, ts=2000, source="test")
        self.assertEqual(affect.current_state("c1", now=1000)["valence"], 0.5)


if __name__ == "__main__":
    unittest.main()
