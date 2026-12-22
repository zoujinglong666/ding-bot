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
        """P1（2026-12-22）：低风险意图的缺槽不再由工程硬判，澄清权归模型。

        原断言要求「chitchat+画像 ⇒ 缺 target_ref」，那会让
        「陈潘这个人你觉得怎么样 给他打分」被反问「请补充：具体人名」——
        模型已经理解，工程又用一条更差的规则重判一次并覆盖它
        （docs/ARCHITECTURE_REVIEW.md 病灶 A）。
        新边界：工程只对安全关键意图（写操作/导出/发送）守住必填槽位。
        """
        self.assertEqual(
            infer_missing_slots("chitchat", {"casual_mode": "persona_observation"},
                                "分析一下性格画像"), [])
        self.assertEqual(
            infer_missing_slots("chitchat", {"casual_mode": "banter"},
                                "吐槽一下陈潘"), [])
        # 语义可选槽位：问题里写了人名也不能当成「工程已确认槽位」，
        # 也不许工程凭问题文本硬判缺槽。
        self.assertEqual(
            infer_missing_slots("person_profile", {}, "查一下陈潘的职位"), [])
        # 安全关键意图仍然由工程守住必填槽位（确定性层不能被清空）。
        self.assertEqual(
            infer_missing_slots("leave_create", {}, "我要请假"),
            ["leave_type", "start", "end"])
        self.assertEqual(
            infer_missing_slots("work_chat_export", {}, "导出工作聊天记录"),
            ["person", "start", "end"])
        # 门禁：低风险意图的缺槽不触发强制澄清。
        self.assertEqual(
            decide_gate({"intent": "chitchat", "mode": "answer",
                         "missingSlots": ["target_ref"]}), "continue")
        self.assertEqual(
            decide_gate({"intent": "person_profile", "mode": "execute",
                         "missingSlots": ["target_ref"]}), "continue")
        # 门禁：安全关键意图缺槽仍然必须澄清。
        self.assertEqual(
            decide_gate({"intent": "leave_create", "mode": "execute",
                         "missingSlots": ["leave_type"]}), "clarify")
        # 模型自己要求澄清时，澄清必须照常发生（澄清权在模型手里）。
        self.assertEqual(
            decide_gate({"intent": "chitchat", "mode": "clarify",
                         "clarify_question": "你想问哪方面？"}), "clarify")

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
