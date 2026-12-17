# -*- coding: utf-8 -*-
"""回归：规则兜底/限流时 general 必须变成显式 abstain，不许进工具链。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core.intent_layer import resolve_intent_decision  # noqa: E402
from app.intent.agent_intent import ABSTAIN_CLARIFY, ABSTAIN_INTENT, mark_abstain  # noqa: E402


class TestMarkAbstain(unittest.TestCase):
    def test_general_from_untrusted_source_is_abstain(self) -> None:
        out = mark_abstain({"intent": "general", "source": "rule-fallback",
                            "confidence": 0.5, "next_action": "commit"})
        self.assertEqual(out["intent"], ABSTAIN_INTENT)
        self.assertTrue(out["need_clarify"])
        self.assertEqual(out["next_action"], "ask_clarify")
        self.assertEqual(out["clarify_question"], ABSTAIN_CLARIFY)
        self.assertEqual(out["confidence"], 0.0)
        self.assertEqual(out["plan"], [])

    def test_specific_rule_intent_untouched(self) -> None:
        src = {"intent": "leader", "source": "fallback", "slots": {"target": "张三"}}
        self.assertEqual(mark_abstain(src), src)

    def test_trusted_llm_general_untouched(self) -> None:
        src = {"intent": "general", "source": "llm", "confidence": 0.7}
        self.assertEqual(mark_abstain(src), src)


class TestClassifyIntentLLMFallback(unittest.TestCase):
    """LLM 不可用 / 返回非法标签时，general 兜底必须升级为 abstain。"""

    def test_rate_limit_returns_abstain(self) -> None:
        q = " RateLimit  abstain 测试 " + str(time.time_ns())
        with patch.object(rb, "_model_blocked", return_value=True):
            out = asyncio.run(rb.classify_intent_llm(q, "测试", "eval-oid"))
        self.assertEqual(out["intent"], ABSTAIN_INTENT)
        self.assertEqual(out["source"], "rate-limit")
        self.assertTrue(out["need_clarify"])

    def test_model_exception_returns_abstain(self) -> None:
        q = " 异常兜底 abstain 测试 " + str(time.time_ns())
        with patch.object(rb, "_langchain_text",
                          AsyncMock(side_effect=RuntimeError("model down"))), \
                patch.object(rb, "_note_model_error"):
            out = asyncio.run(rb.classify_intent_llm(q, "测试", "eval-oid"))
        self.assertEqual(out["intent"], ABSTAIN_INTENT)
        self.assertEqual(out["source"], "rule-fallback")
        self.assertTrue(out["need_clarify"])

    def test_invalid_label_falls_back_to_abstain(self) -> None:
        q = " 非法标签 abstain 测试 " + str(time.time_ns())
        payload = '{"intent":"totally_made_up","confidence":0.9,"slots":{}}'
        with patch.object(rb, "_langchain_text", AsyncMock(return_value=payload)):
            out = asyncio.run(rb.classify_intent_llm(q, "测试", "eval-oid"))
        self.assertEqual(out["intent"], ABSTAIN_INTENT)
        self.assertEqual(out["source"], "rule-fallback")

    def test_llm_general_stays_general(self) -> None:
        q = " LLM 主动 general 测试 " + str(time.time_ns())
        payload = ('{"intent":"general","confidence":0.6,"slots":{},'
                   '"evidence":[{"quote":"' + q + '","supports":"开放问题"}],'
                   '"next_action":"commit"}')
        with patch.object(rb, "_langchain_text", AsyncMock(return_value=payload)):
            out = asyncio.run(rb.classify_intent_llm(q, "测试", "eval-oid"))
        self.assertEqual(out["intent"], "general")
        self.assertEqual(out["source"], "llm")
        self.assertFalse(out["need_clarify"])


class TestAbstainNeverEntersToolChain(unittest.TestCase):
    def test_dispatch_intent_short_circuits(self) -> None:
        abstain = {"intent": ABSTAIN_INTENT,
                   "clarify_question": ABSTAIN_CLARIFY, "slots": {}}
        with patch.object(rb, "normalize_slots",
                          side_effect=AssertionError("弃权不应进入工具链")):
            tag, answer = asyncio.run(rb.dispatch_intent(
                abstain, "cidTEST", "sender", "随便问问", "oid"))
        self.assertIsNone(tag)
        self.assertEqual(answer, ABSTAIN_CLARIFY)

    def test_answer_with_tools_short_circuits(self) -> None:
        answer, used = asyncio.run(rb.answer_with_tools(
            "cidTEST", "sender", "随便问问", "oid",
            intent_decision={"intent": ABSTAIN_INTENT}))
        self.assertEqual(answer, ABSTAIN_CLARIFY)
        self.assertFalse(used)

    def test_intent_layer_routes_to_clarify(self) -> None:
        decision = resolve_intent_decision("随便问问", {
            "intent": ABSTAIN_INTENT, "confidence": 0.0,
            "need_clarify": True, "clarify_question": ABSTAIN_CLARIFY,
        })
        self.assertEqual(decision.intent, ABSTAIN_INTENT)
        self.assertEqual(decision.route, "clarify")
        self.assertTrue(decision.need_clarify)


if __name__ == "__main__":
    unittest.main()
