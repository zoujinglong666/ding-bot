# -*- coding: utf-8 -*-
"""主动学习反馈层测试：记录去重、桶统计、成本乘数学习。"""
import os
import tempfile
import time
import unittest

from app.agent_core import feedback as fb


class FeedbackTest(unittest.TestCase):
    """隔离 FEEDBACK_DB；用 NamedTemporaryFile 避免 Windows 目录清理的文件锁。"""

    def setUp(self):
        self.orig_db = os.environ.get("FEEDBACK_DB")
        h = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h.close()
        self.tmp_db = h.name
        os.environ["FEEDBACK_DB"] = self.tmp_db
        fb._INITIALIZED.discard(self.tmp_db)

    def tearDown(self):
        if self.orig_db is None:
            os.environ.pop("FEEDBACK_DB", None)
        else:
            os.environ["FEEDBACK_DB"] = self.orig_db
        fb._INITIALIZED.discard(self.tmp_db)
        try:
            os.unlink(self.tmp_db)
        except OSError:
            pass

    def test_record_and_dedup(self):
        self.assertTrue(fb.record(1, "speak", feedback=fb.POSITIVE,
                                  scenario="direct", signal="praise"))
        # same decision_id + same feedback 只记一次（防轮询重复写）
        self.assertFalse(fb.record(1, "speak", feedback=fb.POSITIVE,
                                   scenario="direct", signal="praise"))
        # 同一决策不同反馈类型可共存
        self.assertTrue(fb.record(1, "speak", feedback=fb.IGNORED,
                                  scenario="direct", signal="praise"))
        self.assertEqual(len(fb.recent_feedback()), 2)

    def test_invalid_type_rejected(self):
        self.assertFalse(fb.record(1, "speak", feedback="bogus"))
        self.assertEqual(fb.recent_feedback(), [])

    def test_bucket_stats_classifies_tp_fp_fn(self):
        now = time.time()
        fb.record(1, "speak", feedback=fb.POSITIVE, scenario="direct",
                  signal="insult", now=now)
        fb.record(2, "speak", feedback=fb.NEGATIVE, scenario="direct",
                  signal="insult", now=now)
        fb.record(3, "speak", feedback=fb.NEGATIVE, scenario="direct",
                  signal="insult", now=now)
        fb.record(4, "suppress", feedback=fb.MISSED, scenario="direct",
                  signal="insult", now=now)
        fb.record(5, "speak", feedback=fb.IGNORED, scenario="direct",
                  signal="insult", now=now)
        s = fb.bucket_stats("direct", "insult")
        self.assertEqual(s["positive"], 1)
        self.assertEqual(s["negative"], 2)
        self.assertEqual(s["ignored"], 1)
        self.assertEqual(s["missed"], 1)
        self.assertEqual(s["tp"], 1)
        self.assertEqual(s["fp"], 2)
        self.assertEqual(s["fn"], 1)
        # 桶隔离：别的 signal 桶不应混入
        self.assertEqual(fb.bucket_stats("direct", "praise")["tp"], 0)

    def test_learned_multipliers_cold_start(self):
        """样本不足（<3）必须返回 1.0，冷启动不被噪声带偏。"""
        self.assertEqual(fb.learned_multipliers("direct", "insult"), (1.0, 1.0))

    def test_learned_multipliers_raise_fp_on_false_positives(self):
        now = time.time()
        for i in range(3):
            fb.record(i, "speak", feedback=fb.NEGATIVE, scenario="about",
                      signal="neutral", now=now)
        fp_mult, fn_mult = fb.learned_multipliers("about", "neutral")
        self.assertGreater(fp_mult, 1.0, "误报多应抬高 FP 成本（更保守）")
        self.assertAlmostEqual(fn_mult, 1.0)

    def test_learned_multipliers_raise_fn_on_missed(self):
        now = time.time()
        for i in range(3):
            fb.record(i, "suppress", feedback=fb.MISSED, scenario="clock",
                      signal="neutral", now=now)
        fp_mult, fn_mult = fb.learned_multipliers("clock", "neutral")
        self.assertAlmostEqual(fp_mult, 1.0)
        self.assertGreater(fn_mult, 1.0, "漏报多应抬高 FN 成本（更主动）")


if __name__ == "__main__":
    unittest.main()
