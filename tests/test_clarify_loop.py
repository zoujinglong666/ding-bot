# -*- coding: utf-8 -*-
"""回归：澄清风暴——commit 决策被校准强制改成澄清、点选回灌再次挂卡。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.confidence import calibrate  # noqa: E402

COMPETING = [
    {"intent": "general", "why_rejected": "弱证据"},
    {"intent": "chitchat", "why_rejected": "无关"},
]


def _intent(next_action: str, confidence: float, with_evidence: bool = True) -> dict:
    return {
        "source": "llm",
        "confidence": confidence,
        "evidence": [{"quote": "原文", "supports": "意图"}] if with_evidence else [],
        "competing_intents": COMPETING,
        "ambiguity": {"type": "none", "detail": ""},
        "next_action": next_action,
    }


class TestClarifyLoop(unittest.TestCase):
    def test_commit_with_mid_band_does_not_clarify(self) -> None:
        """日志 badcase：next=commit + route_disagree -> band=mid 却挂了卡片。"""
        out = calibrate(_intent("commit", 0.95), route_agreement="disagree")
        self.assertEqual(out["band"], "mid")
        self.assertFalse(out["should_clarify"])

    def test_ask_clarify_still_clarifies(self) -> None:
        out = calibrate(_intent("ask_clarify", 0.45))
        self.assertTrue(out["should_clarify"])

    def test_low_band_still_clarifies(self) -> None:
        out = calibrate(_intent("commit", 0.3, with_evidence=False))
        self.assertEqual(out["band"], "low")
        self.assertTrue(out["should_clarify"])

    def test_abort_still_clarifies(self) -> None:
        out = calibrate(_intent("abort", 0.8))
        self.assertTrue(out["should_clarify"])


    def test_actionable_plan_skips_clarify_even_at_low_band(self) -> None:
        """日志 badcase：今天谁请假了 有 plan+action 槽位，却先出卡片再出答案。"""
        intent = _intent("ask_clarify", 0.3)
        intent["ambiguity"] = {"type": "missing_slot", "detail": ""}
        intent["plan"] = [{"step": 1, "action": "probe_data", "purpose": "查今日请假"}]
        intent["slots"] = {"time": "今天", "action": "query_leave"}
        out = calibrate(intent, route_agreement="disagree")
        self.assertEqual(out["band"], "low")
        self.assertIn("actionable_plan", out["reasons"])
        self.assertFalse(out["should_clarify"])

    def test_competing_reasons_no_longer_change_score(self) -> None:
        # 校准改为分桶实测：竞争意图理由空泛只记录原因，不再手调 -0.1 扣分。
        strong = _intent("commit", 0.9)
        weak = _intent("commit", 0.9)
        strong["competing_intents"] = [{"intent": "chitchat", "why_rejected": "有明确查询动作"}]
        weak["competing_intents"] = [{"intent": "chitchat", "why_rejected": ""}]
        self.assertEqual(calibrate(strong)["score"], calibrate(weak)["score"])
        self.assertIn("weak_competing=1", " ".join(calibrate(weak)["reasons"]))

    def test_two_weak_candidates_still_clarify_on_commit(self) -> None:
        """证据化门禁：两个候选都没有拒绝理由时，commit 不能覆盖歧义。"""
        intent = _intent("commit", 0.8)
        intent["competing_intents"] = [
            {"intent": "speaker_stats"},
            {"intent": "unspoken"},
        ]
        out = calibrate(intent)
        self.assertTrue(any("weak_competing=2" in r for r in out["reasons"]))
        self.assertEqual(out["candidates"], ["speaker_stats", "unspoken"])
        self.assertTrue(out["should_clarify"])

    def test_actionable_plan_overrides_two_weak_candidates(self) -> None:
        """有明确动作槽位和 plan 时仍直接执行，避免重复回答。"""
        intent = _intent("ask_clarify", 0.8)
        intent["competing_intents"] = [
            {"intent": "speaker_stats"},
            {"intent": "unspoken"},
        ]
        intent["plan"] = [{"step": 1, "action": "probe_data"}]
        intent["slots"] = {"action": "query_leave"}
        out = calibrate(intent)
        self.assertIn("actionable_plan", out["reasons"])
        self.assertFalse(out["should_clarify"])

    def test_missing_slot_without_plan_still_clarifies(self) -> None:
        intent = _intent("ask_clarify", 0.4, with_evidence=False)
        intent["ambiguity"] = {"type": "missing_slot", "detail": ""}
        intent["slots"] = {"time": "今天"}
        out = calibrate(intent)
        self.assertTrue(out["should_clarify"])


if __name__ == "__main__":
    unittest.main()
