# -*- coding: utf-8 -*-
"""回归：置信度三条标尺分离；向量/规则走分桶实测，LLM 保留自报+硬上限。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core import confidence  # noqa: E402
from evals.check_calibration import check as calibration_check  # noqa: E402


class TestCalibrationTable(unittest.TestCase):
    def test_table_matches_labelled_data(self) -> None:
        self.assertEqual(calibration_check(), [])

    def test_two_scales_are_separate(self) -> None:
        self.assertIn("rule", confidence._TABLE)
        self.assertIn("vector", confidence._TABLE)
        self.assertNotIn("llm", confidence._TABLE)

    def test_interpolation_and_bounds(self) -> None:
        # 分桶中心 0.875/0.925 的实测准确率都是 1.0，边界之外按端点取值。
        self.assertEqual(confidence.calibrated_score(0.92, "rule"), 1.0)
        self.assertEqual(confidence.calibrated_score(0.6, "vector"), 1.0)
        with patch.object(confidence, "_TABLE", {}):
            self.assertEqual(confidence.calibrated_score(0.7, "rule"), 0.7)


class TestCalibrateScales(unittest.TestCase):
    @staticmethod
    def _intent(source: str, score: float) -> dict:
        return {"source": source, "confidence": score,
                "evidence": [{"quote": "原文", "supports": "意图"}],
                "competing_intents": [], "ambiguity": {"type": "none"},
                "next_action": "commit"}

    def test_vector_uses_calibrated_scale(self) -> None:
        out = confidence.calibrate(self._intent("vector", 0.82))
        self.assertIn("scale=vector", " ".join(out["reasons"]))
        self.assertEqual(out["score"], confidence.calibrated_score(0.82, "vector"))

    def test_rule_fallback_uses_rule_scale(self) -> None:
        out = confidence.calibrate(self._intent("rule-fallback", 0.93))
        self.assertIn("scale=rule", " ".join(out["reasons"]))
        self.assertEqual(out["score"], confidence.calibrated_score(0.93, "rule"))

    def test_llm_keeps_self_report_no_bonus(self) -> None:
        out = confidence.calibrate(self._intent("llm", 0.9),
                                   route_agreement="agree")
        reasons = " ".join(out["reasons"])
        self.assertIn("scale=llm", reasons)
        self.assertNotIn("+0.05", reasons)
        self.assertNotIn("(-", reasons)
        self.assertEqual(out["score"], 0.9)  # agree 不再加分

    def test_llm_hard_caps_still_apply(self) -> None:
        out = confidence.calibrate(self._intent("llm", 0.95),
                                   route_agreement="disagree")
        self.assertEqual(out["score"], 0.6)
        no_evidence = self._intent("llm", 0.95)
        no_evidence["evidence"] = []
        self.assertEqual(confidence.calibrate(no_evidence)["score"], 0.5)


if __name__ == "__main__":
    unittest.main()
