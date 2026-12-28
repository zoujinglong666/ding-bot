# -*- coding: utf-8 -*-
"""模型链路审查回归：502 引擎临时不可用应可重试，5xx 话术可读，取消不算模型失败。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _exc_502() -> Exception:
    return Exception(
        "Error code: 502 - {'error': {'message': 'engine is not available temporarily', "
        "'type': 'inference_error', 'code': '502'}}")


class ModelResilienceTest(unittest.TestCase):
    def test_502_engine_unavailable_is_transient_and_retried(self) -> None:
        from app.integrations import model_gateway as mg

        self.assertTrue(mg._is_transient_busy(_exc_502()))
        self.assertFalse(mg._is_transient_busy(Exception("Error code: 400 - bad request")))

        calls = []

        async def create(**kwargs):
            calls.append(kwargs)
            if len(calls) < 3:
                raise _exc_502()
            return "ok-response"

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        trace = {"attempts": 0, "failed_models": []}
        with patch.object(mg.asyncio, "sleep", AsyncMock()) as sleep:
            got = asyncio.run(mg._create_with_retry(
                client, model="sensenova-6.9-flash", messages=[], kwargs={},
                trace=trace))
        self.assertEqual(got, "ok-response")
        self.assertEqual(len(calls), 3)
        self.assertEqual(trace["attempts"], 3)
        self.assertEqual(sleep.await_count, 2)
        self.assertEqual(trace["failed_models"], ["sensenova-6.9-flash"])

    def test_non_transient_error_not_retried(self) -> None:
        from app.integrations import model_gateway as mg

        calls = []

        async def create(**kwargs):
            calls.append(kwargs)
            raise Exception("Error code: 400 - invalid request")

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        trace = {"attempts": 0, "failed_models": []}
        with patch.object(mg.asyncio, "sleep", AsyncMock()) as sleep:
            with self.assertRaises(Exception):
                asyncio.run(mg._create_with_retry(
                    client, model="m", messages=[], kwargs={}, trace=trace))
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleep.await_count, 0)

    def test_502_has_readable_model_error_message(self) -> None:
        from app.agent_core.pipeline import degrade

        exc = _exc_502()
        self.assertEqual(degrade.model_error_brief(exc), "模型服务暂时不可用（502）")
        self.assertTrue(degrade.looks_like_model_error(exc))
        decision = degrade.decide_failure(exc)
        self.assertEqual(decision.action, degrade.DEGRADE)
        self.assertIn("502", decision.answer)
        self.assertIn("模型服务暂时不可用", decision.answer)

    def test_dashboard_summary_does_not_count_cancelled_as_model_failure(self) -> None:
        from evals import answer_dashboard as d

        calls = [
            {"ok": True, "cancelled": False},
            {"ok": False, "cancelled": True, "purpose": "rag_rerank"},
            {"ok": False, "cancelled": False, "purpose": "answer"},
        ]
        totals = d._model_totals(calls)
        self.assertEqual(totals["model_failures"], 1)

    def test_thinking_disabled_also_passes_sensenova_thinking_type(self) -> None:
        from app.integrations import model_gateway as mg

        with patch.dict("os.environ", {"LLM_THINKING": ""}):
            body = mg._with_thinking({"max_tokens": 8}).get("extra_body")
        self.assertEqual(body.get("enable_thinking"), False)
        self.assertEqual(body.get("thinking"), {"type": "disabled"})
        with patch.dict("os.environ", {"LLM_THINKING": "1"}):
            body_on = mg._with_thinking({"max_tokens": 8}).get("extra_body")
        self.assertEqual(body_on.get("enable_thinking"), True)
        self.assertEqual(body_on.get("thinking"), {"type": "enabled"})

    def test_truncated_tool_json_is_not_executed_as_empty_args(self) -> None:
        from app.runtime import reply_bot

        truncated = '[TOOL] run_calculation {"code": "print(1'
        texts = [truncated, "\u8fd9\u6b21\u6ca1\u6709\u6cd5\u7b97\u51fa\u7ed3\u679c\u3002"]
        tool = AsyncMock()
        with patch.object(reply_bot, "_planner_needed", lambda q: False), \
                patch.object(reply_bot, "_plan_from_intent", lambda d, a: None), \
                patch.object(reply_bot, "fallback_plan_for_intent", lambda d: None), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "_model_answer_failed", return_value=""), \
                patch.object(reply_bot, "_langchain_text", AsyncMock(side_effect=texts)), \
                patch.object(reply_bot, "run_tool_structured", tool):
            answer, _used = asyncio.run(reply_bot.answer_with_tools(
                "cid-truncated-json", "\u5f20\u4e09", "\u7b97\u4e00\u4e0b 1+1",
                deadline=time.monotonic() + 60))
        tool.assert_not_awaited()
        self.assertIn("\u6ca1\u6709\u6cd5\u7b97\u51fa", answer)

    def test_empty_model_answer_is_reported_not_blank_fallback(self) -> None:
        from app.runtime import reply_bot

        resp = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=""))])
        fake_client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=AsyncMock(return_value=resp))))
        with patch.object(reply_bot, "_langchain_text",
                          AsyncMock(return_value=None)), \
                patch.object(reply_bot, "ai_client", fake_client), \
                patch.object(reply_bot, "_planner_needed", return_value=False), \
                patch.object(reply_bot, "_plan_from_intent", return_value=None), \
                patch.object(reply_bot, "fallback_plan_for_intent", return_value=None), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "_model_answer_failed", return_value=""):
            text, _used = asyncio.run(reply_bot.answer_with_tools(
                "cid-empty", "张三", "你好", deadline=time.monotonic() + 60))
        self.assertIn("模型返回空内容", text)
        self.assertNotIn("没想好怎么回", text)


if __name__ == "__main__":
    unittest.main()
