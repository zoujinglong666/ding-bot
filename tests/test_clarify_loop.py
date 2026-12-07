# -*- coding: utf-8 -*-
"""回归：澄清风暴——commit 决策被校准强制改成澄清、点选回灌再次挂卡。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core.confidence import calibrate  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
