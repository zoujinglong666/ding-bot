# -*- coding: utf-8 -*-
"""2026-12-08 新增：结构化意图契约、mode/missingSlots 与统一门禁回归。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intent import agent_intent  # noqa: E402
from app.agent_core.intent_contract import (  # noqa: E402
    INTENT_CONTRACT_VERSION, decide_gate, infer_missing_slots, normalize_mode,
    route_intent,
)


class TestIntentContract(unittest.TestCase):
    def test_mode_from_model_or_legacy(self) -> None:
        self.assertEqual(normalize_mode({"mode": "answer", "next_action": "commit"}), "answer")
        self.assertEqual(normalize_mode({"next_action": "ask_clarify"}), "clarify")
        self.assertEqual(normalize_mode({"next_action": "abort"}), "reject")
        self.assertEqual(normalize_mode({"intent": "chitchat", "next_action": "commit"}),
                         "answer")

    def test_missing_slots_are_explicit(self) -> None:
        self.assertEqual(
            infer_missing_slots("leave_create", {}, "我要请假"),
            ["leave_type", "start", "end"])
        self.assertEqual(
            infer_missing_slots("leave_query", {}, "查看我的请假"), [])
        self.assertEqual(
            infer_missing_slots("document_send", {}, "找文件"),
            ["doc", "target"])

    def test_gate_prefers_schema_and_risk(self) -> None:
        self.assertEqual(decide_gate({"intent": "leave_create", "mode": "execute",
                                      "confidence": 0.99,
                                      "missingSlots": ["start"]}), "clarify")
        self.assertEqual(decide_gate({"intent": "leave_create", "mode": "execute",
                                      "confidence": 0.99,
                                      "missingSlots": []}), "confirm")
        self.assertEqual(decide_gate({"intent": "leave_query", "mode": "reject",
                                      "confidence": 0.99}), "reject")
        self.assertEqual(decide_gate({"intent": "chitchat", "mode": "answer",
                                      "confidence": 0.2}), "continue")

    def test_route_aliases_preserve_new_intents(self) -> None:
        self.assertEqual(route_intent("document_send"), "document_qa")
        self.assertEqual(route_intent("leave_query"), "action")

    def test_chitchat_persona_requires_target(self) -> None:
        self.assertEqual(
            infer_missing_slots("chitchat", {"casual_mode": "persona_observation"},
                                "分析一下性格画像"), ["target_ref"])
        self.assertEqual(
            infer_missing_slots("chitchat", {"casual_mode": "banter"},
                                "吐槽一下陈潘"), [])

    def test_normalizer_attaches_contract_fields(self) -> None:
        result = agent_intent._normalize_intent_result(
            {"intent": "leave_query", "mode": "execute", "confidence": 0.95,
             "evidence": [{"quote": "查看我的请假", "supports": "查询"}]},
            agent_intent.classify_intent("查看我的请假"), "查看我的请假")
        self.assertEqual(result["mode"], "execute")
        self.assertEqual(result["missingSlots"], [])
        self.assertEqual(result["contractVersion"], INTENT_CONTRACT_VERSION)
        self.assertTrue(result["promptVersion"])
        self.assertIn("[INTENT-SHADOW]", result["shadow"])

    def test_new_intents_registered(self) -> None:
        for name in ("leave_query", "leave_create", "document_send"):
            self.assertIn(name, agent_intent.ALLOWED_INTENTS)
            self.assertIn(name, agent_intent.INTENT_TOOLS)


if __name__ == "__main__":
    unittest.main()
