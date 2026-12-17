# -*- coding: utf-8 -*-
"""回归：规则层置信度必须是「实测值」，不能是手写魔数。

P27：classify_intent 里的 0.92/0.95/0.98 与真实精度无关，改一条正则后
置信度不跟着变，高置信错误就会被直接执行。现在：
- 置信度来自 Laplace 平滑精度的实测；
- evals/check_confidence.py 在 CI 对账，本测试做同等校验。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intent.agent_intent import (  # noqa: E402
    RULE_CONFIDENCE, UNMEASURED_RULE_INTENTS, classify_intent,
)
from evals.measure_rule_confidence import laplace_confidence, measure  # noqa: E402


class TestRuleConfidence(unittest.TestCase):
    def test_laplace_formula(self) -> None:
        # 12 条全中不会得到 1.0，样本少自然收敛
        self.assertEqual(laplace_confidence(12, 0), 0.93)
        self.assertEqual(laplace_confidence(6, 0), 0.88)
        self.assertEqual(laplace_confidence(0, 0), 0.5)
        self.assertLess(laplace_confidence(1, 0), laplace_confidence(12, 0))

    def test_table_matches_measurement(self) -> None:
        measured = measure("rule")
        for intent, value in measured.items():
            with self.subTest(intent=intent):
                self.assertIn(intent, RULE_CONFIDENCE,
                              "规则能判出的意图必须登记实测置信度")
                self.assertAlmostEqual(RULE_CONFIDENCE[intent], value, delta=0.011)

    def test_no_dead_entries(self) -> None:
        measured = measure("rule")
        for intent in RULE_CONFIDENCE:
            if intent in UNMEASURED_RULE_INTENTS:
                continue
            with self.subTest(intent=intent):
                self.assertIn(intent, measured, "配置了却从未判出，疑似死配置")

    def test_classify_uses_measured_value(self) -> None:
        out = classify_intent("张三的联系方式发我")
        self.assertEqual(out["intent"], "contact_info")
        self.assertEqual(out["confidence"], RULE_CONFIDENCE["contact_info"])

    def test_fallback_stays_low(self) -> None:
        out = classify_intent("随便聊聊这个需求怎么排优先级")
        self.assertEqual(out["intent"], "general")
        self.assertEqual(out["confidence"], 0.5)


if __name__ == "__main__":
    unittest.main()
