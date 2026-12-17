# -*- coding: utf-8 -*-
"""健康度报告测试：缺表/缺列不崩、统计口径正确。"""
import os
import tempfile
import time
import unittest

from app.agent_core import feedback as fb
from app.agent_core import health_report as hr
from app.agent_core import speak_gate as sg


class HealthReportTest(unittest.TestCase):
    def setUp(self):
        self.orig_speak = os.environ.get("SPEAK_GATE_DB")
        self.orig_fb = os.environ.get("FEEDBACK_DB")
        h1 = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h1.close()
        h2 = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h2.close()
        self.speak_db, self.fb_db = h1.name, h2.name
        os.environ["SPEAK_GATE_DB"] = self.speak_db
        os.environ["FEEDBACK_DB"] = self.fb_db
        sg._INITIALIZED.discard(self.speak_db)
        fb._INITIALIZED.discard(self.fb_db)

    def tearDown(self):
        for key, orig in (("SPEAK_GATE_DB", self.orig_speak),
                          ("FEEDBACK_DB", self.orig_fb)):
            if orig is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = orig
        sg._INITIALIZED.discard(self.speak_db)
        fb._INITIALIZED.discard(self.fb_db)
        for p in (self.speak_db, self.fb_db):
            try:
                os.unlink(p)
            except OSError:
                pass

    def _seed_decisions(self):
        now = time.time()
        conn = sg._connect()
        for action, gate, reason in (
            ("speak", "", "该回应"),
            ("speak", "", "该回应"),
            ("suppress", "dedup", "重复"),
            ("suppress", "", "模型输出无法解析"),
        ):
            conn.execute(
                "INSERT INTO speak_decisions (chat_id, trigger_kind, dedup_key, action, "
                "reason, hard_gate, llm_action, created_at) VALUES (?,?,?,?,?,?,?,?)",
                ("c1", "relevance", "k", action, reason, gate, "", now))
        conn.commit()
        conn.close()

    def test_empty_db_renders_without_crash(self):
        """空库（表刚建、零数据）也要能出报告。"""
        data = hr.collect(24)
        self.assertTrue(data["decisions"]["available"])
        self.assertEqual(data["decisions"]["total"], 0)
        text = hr.render_markdown(data)
        self.assertIn("主动决策健康度", text)

    def test_decision_stats(self):
        self._seed_decisions()
        d = hr.collect_decisions(24)
        self.assertEqual(d["total"], 4)
        self.assertEqual(d["actions"]["speak"], 2)
        self.assertEqual(d["actions"]["suppress"], 2)
        self.assertAlmostEqual(d["speak_rate"], 0.5)
        self.assertEqual(d["hard_gates"].get("dedup"), 1)
        self.assertEqual(d["llm_bad"], 1, "reason 含「无法解析」应计入判断失败")

    def test_feedback_learning_progress(self):
        """样本不足时必须明确报出「还差几条」且乘数为 1.0。"""
        now = time.time()
        fb.record(1, "speak", feedback=fb.POSITIVE, scenario="direct",
                  signal="ack", now=now)
        fb.record(2, "speak", feedback=fb.IGNORED, scenario="direct",
                  signal="ack", now=now)
        f = hr.collect_feedback()
        self.assertEqual(f["total_samples"], 1, "ignored 不计入有效学习样本")
        bucket = next(b for b in f["buckets"]
                      if b["scenario"] == "direct" and b["signal"] == "ack")
        self.assertEqual(bucket["samples"], 1)
        self.assertEqual(bucket["need"], sg.LEARN_MIN_SAMPLES - 1)
        self.assertFalse(bucket["learning_active"])
        self.assertEqual((bucket["fp_mult"], bucket["fn_mult"]), (1.0, 1.0))
        self.assertFalse(f["any_active"])

    def test_learning_active_when_enough_samples(self):
        now = time.time()
        for i in range(sg.LEARN_MIN_SAMPLES):
            fb.record(i, "speak", feedback=fb.NEGATIVE, scenario="about",
                      signal="neutral", now=now)
        f = hr.collect_feedback()
        bucket = next(b for b in f["buckets"] if b["scenario"] == "about")
        self.assertTrue(bucket["learning_active"])
        self.assertGreater(bucket["fp_mult"], 1.0, "误报多应抬高 FP 乘数")
        self.assertTrue(f["any_active"])

    def test_render_flags_inactive_learning(self):
        self._seed_decisions()
        text = hr.render_markdown(hr.collect(24))
        self.assertIn("学习尚未生效", text)

    def test_missing_db_is_graceful(self):
        """DB 文件不存在时返回 available=False，不抛异常。"""
        os.environ["SPEAK_GATE_DB"] = os.path.join(tempfile.gettempdir(), "nope_x.sqlite")
        sg._INITIALIZED.discard(os.environ["SPEAK_GATE_DB"])
        d = hr.collect_decisions(24)
        self.assertFalse(d["available"])
        self.assertIn("不存在", hr.render_markdown(hr.collect(24)))


if __name__ == "__main__":
    unittest.main()
