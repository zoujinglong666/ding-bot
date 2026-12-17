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

from app.agent_core import confidence  # noqa: E402
from evals.check_calibration import check as calibration_check  # noqa: E402


class TestCalibrationTable(unittest.TestCase):
    def test_table_matches_labelled_data(self) -> None:
        self.assertEqual(calibration_check(), [])

    def test_two_scales_are_separate(self) -> None:
        self.assertIn("rule", confidence._TABLE)
        self.assertIn("vector", confidence._TABLE)
        self.assertNotIn("llm", confidence._TABLE)

    def test_interpolation_and_bounds(self) -> None:
        # 分桶由 evals/calibrate_confidence.py --write 生成，断言插值落在
        # 相邻桶的实测准确率之间，而不是写死某次标定的具体数值。
        for scale in ("rule", "vector"):
            buckets = [b for b in confidence._TABLE[scale]
                       if int(b.get("n") or 0) >= 1]
            accs = [float(b["accuracy"]) for b in buckets]
            got = confidence.calibrated_score(0.92, scale)
            self.assertGreaterEqual(got, min(accs), scale)
            self.assertLessEqual(got, max(accs), scale)
            low_bound = min(float(b["lo"]) for b in buckets)
            self.assertLessEqual(confidence.calibrated_score(
                low_bound / 2, scale), confidence._MID)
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
        # 向量标尺有低样本门槛：calibrate 不采信 n<20 的桶，单调调用
        # calibrated_score 必须传同一门槛才能对账（2026-12-12 事故修复）。
        self.assertEqual(out["score"], confidence.calibrated_score(
            0.82, "vector", min_n=confidence.VECTOR_BUCKET_MIN_N))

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
