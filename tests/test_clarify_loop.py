# -*- coding: utf-8 -*-
"""回归：澄清决策只来自意图模型的结构化输出，校准层只做观测。

旧实现曾由 calibrate.should_clarify 按置信度/竞争候选/动作计划二次改写澄清，
造成 commit 被改成澄清、卡片回灌再挂卡的澄清风暴。新契约：
- calibrate 返回 {score, band, reasons, candidates}，不产出 should_clarify；
- need_clarify / clarify_question / next_action 只来自模型输出。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.confidence import calibrate  # noqa: E402
from app.agent_core.intent_layer import resolve_intent_decision  # noqa: E402
from app.runtime import reply_bot  # noqa: E402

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
    def test_calibrate_has_no_clarify_decision_key(self) -> None:
        """校准是纯观测：任何输入都不产出 should_clarify。"""
        for raw in (
            _intent("commit", 0.95),
            _intent("ask_clarify", 0.45),
            _intent("commit", 0.3, with_evidence=False),
            _intent("abort", 0.8),
        ):
            out = calibrate(raw)
            self.assertNotIn("should_clarify", out)
            self.assertEqual(set(out), {"score", "band", "reasons", "candidates"})

    def test_commit_with_mid_band_does_not_clarify(self) -> None:
        """日志 badcase：next=commit + route_disagree -> band=mid 但不澄清。"""
        out = calibrate(_intent("commit", 0.95), route_agreement="disagree")
        self.assertEqual(out["band"], "mid")
        self.assertNotIn("should_clarify", out)
        decision = resolve_intent_decision("今天谁发言最多", {
            "intent": "speaker_stats", "confidence": 0.4,
            "next_action": "commit", "source": "llm"})
        self.assertFalse(decision.need_clarify)
        self.assertNotEqual(decision.route, "clarify")

    def test_model_ask_clarify_still_clarifies(self) -> None:
        """模型显式 ask_clarify/need_clarify 时，裁决层保留澄清。"""
        out = calibrate(_intent("ask_clarify", 0.45))
        self.assertNotIn("should_clarify", out)
        decision = resolve_intent_decision("这个呢", {
            "intent": "general", "confidence": 0.45,
            "need_clarify": True, "clarify_question": "你是指哪份文档？",
            "source": "llm"})
        self.assertTrue(decision.need_clarify)
        self.assertEqual(decision.route, "clarify")
        self.assertEqual(decision.clarify_question, "你是指哪份文档？")

    def test_low_band_does_not_clarify_without_model_request(self) -> None:
        """低置信本身不再触发澄清；模型未要求澄清时保持原意图。"""
        out = calibrate(_intent("commit", 0.3, with_evidence=False))
        self.assertEqual(out["band"], "low")
        decision = resolve_intent_decision("今天谁发言最多", {
            "intent": "speaker_stats", "confidence": 0.3,
            "next_action": "commit", "source": "llm"})
        self.assertFalse(decision.need_clarify)
        self.assertNotEqual(decision.route, "clarify")

    def test_abort_observation_still_recorded_and_gate_rejects(self) -> None:
        intent = _intent("abort", 0.8)
        intent["plan"] = [{"step": 1, "action": "probe_data"}]
        intent["slots"] = {"action": "query_leave"}
        out = calibrate(intent)
        self.assertNotIn("should_clarify", out)
        self.assertIn("abort_not_overridden_by_plan", out["reasons"])
        from app.agent_core.intent_contract import decide_gate
        self.assertEqual(decide_gate(intent), "reject")

    def test_actionable_plan_skips_clarify_even_at_low_band(self) -> None:
        """日志 badcase：有 plan+action 槽位时直接可执行，不再被校准强制澄清。"""
        intent = _intent("ask_clarify", 0.3)
        intent["ambiguity"] = {"type": "missing_slot", "detail": ""}
        intent["plan"] = [{"step": 1, "action": "probe_data", "purpose": "查今日请假"}]
        intent["slots"] = {"time": "今天", "action": "query_leave"}
        out = calibrate(intent, route_agreement="disagree")
        self.assertEqual(out["band"], "low")
        self.assertIn("actionable_plan", out["reasons"])
        self.assertNotIn("should_clarify", out)
        self.assertTrue(reply_bot._intent_actionable(intent, "今天谁请假了"))
        self.assertTrue(reply_bot._clarify_is_executable(intent, "今天谁请假了"))

    def test_competing_reasons_no_longer_change_score(self) -> None:
        # 校准改为分桶实测：竞争意图理由空泛只记录原因，不再手调 -0.1 扣分。
        strong = _intent("commit", 0.9)
        weak = _intent("commit", 0.9)
        strong["competing_intents"] = [{"intent": "chitchat", "why_rejected": "有明确查询动作"}]
        weak["competing_intents"] = [{"intent": "chitchat", "why_rejected": ""}]
        self.assertEqual(calibrate(strong)["score"], calibrate(weak)["score"])
        self.assertIn("weak_competing=1", " ".join(calibrate(weak)["reasons"]))

    def test_two_weak_candidates_still_clarify_on_commit(self) -> None:
        """竞争候选只作观测：模型 commit 时不因两个弱候选手动改成澄清。"""
        intent = _intent("commit", 0.8)
        intent["competing_intents"] = [
            {"intent": "speaker_stats"},
            {"intent": "unspoken"},
        ]
        out = calibrate(intent)
        self.assertTrue(any("weak_competing=2" in r for r in out["reasons"]))
        self.assertEqual(out["candidates"], ["speaker_stats", "unspoken"])
        self.assertNotIn("should_clarify", out)
        decision = resolve_intent_decision("今天谁发言最多", {
            "intent": "speaker_stats", "confidence": 0.8,
            "competing_intents": intent["competing_intents"],
            "next_action": "commit", "source": "llm"})
        self.assertFalse(decision.need_clarify)
        self.assertNotEqual(decision.route, "clarify")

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
        self.assertNotIn("should_clarify", out)
        self.assertTrue(reply_bot._clarify_is_executable(intent, "今天谁请假了"))

    def test_missing_slot_without_plan_keeps_model_clarify(self) -> None:
        intent = _intent("ask_clarify", 0.4, with_evidence=False)
        intent["ambiguity"] = {"type": "missing_slot", "detail": ""}
        intent["slots"] = {"time": "今天"}
        out = calibrate(intent)
        self.assertNotIn("should_clarify", out)
        decision = resolve_intent_decision("今天请假", {
            "intent": "leave_query", "confidence": 0.4,
            "need_clarify": True, "clarify_question": "请补充要查询的日期范围",
            "source": "llm"})
        self.assertTrue(decision.need_clarify)
        self.assertEqual(decision.route, "clarify")


if __name__ == "__main__":
    unittest.main()
