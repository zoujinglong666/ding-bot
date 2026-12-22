# -*- coding: utf-8 -*-
"""统一观测回归：模型调用 latency/usage 与阶段耗时。

为什么需要这两类事件
--------------------
此前只有意图层手工打一条 `model.called`（没有耗时/token），回答/规划/工具路由
等模型调用完全不可见；阶段耗时也只能靠总耗时猜。观测是后续性能优化的前提，
因此收口到两个唯一归属点：
- 模型网关 `_Completions.create`：每次真实模型调用 emit `model.called`；
- 主链 `_handle_event_impl` 的阶段执行包装：每个阶段 emit `stage.completed`。

这些用例只看观测事实与调用形状，不改变任何业务裁决。
"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.integrations import model_gateway as mg  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402


def _response(content: str = "ok", *, model: str = "served/model", usage=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content=content, tool_calls=None, model_extra={}))],
        model=model,
        usage=usage,
    )


class _FakeCompletions:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def create(self, *, model=None, messages=None, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeClient:
    def __init__(self, responses):
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


class TestGatewayModelObservation(unittest.TestCase):
    def _run_create(self, responses, *, model="test/model", purpose="answer"):
        fake = _FakeClient(responses)
        gateway = mg.ModelClient(primary=fake)
        events: list[tuple[str, dict]] = []

        def capture(event, **payload):
            events.append((event, payload))

        with patch.object(mg, "journal_emit", side_effect=capture):
            try:
                result = asyncio.run(gateway.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": "hi"}],
                    purpose=purpose,
                ))
            except Exception as exc:
                result = exc
        calls = [e for e in events if e[0] == "model.called"]
        return result, calls, fake

    def test_model_called_records_latency_usage_and_purpose(self):
        usage = SimpleNamespace(
            prompt_tokens=120, completion_tokens=30, total_tokens=150,
            prompt_tokens_details=SimpleNamespace(cached_tokens=64))
        resp, events, fake = self._run_create([_response("你好", usage=usage)])
        self.assertEqual(resp.choices[0].message.content, "你好")
        self.assertEqual(len(events), 1)
        _, payload = events[0]
        self.assertEqual(payload.get("purpose"), "answer")
        self.assertEqual(payload.get("model"), "served/model")
        self.assertEqual(payload.get("requested_model"), "test/model")
        self.assertIsInstance(payload.get("latency_ms"), int)
        self.assertGreaterEqual(payload["latency_ms"], 0)
        self.assertEqual(payload.get("prompt_tokens"), 120)
        self.assertEqual(payload.get("completion_tokens"), 30)
        self.assertEqual(payload.get("total_tokens"), 150)
        self.assertEqual(payload.get("cached_tokens"), 64)
        self.assertEqual(payload.get("chars"), 2)
        self.assertIs(payload.get("ok"), True)
        # purpose 是观测参数，绝不能透传给底层 SDK（否则会 TypeError / 污染请求）。
        self.assertNotIn("purpose", fake.completions.calls[0])

    def test_model_called_records_usage_from_dict(self):
        usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
                 "prompt_cache_hit_tokens": 4}
        _, events, _ = self._run_create(
            [_response("x", usage=usage)], model=["a/model", "b/model"])
        payload = events[0][1]
        self.assertEqual(payload.get("prompt_tokens"), 7)
        self.assertEqual(payload.get("completion_tokens"), 3)
        self.assertEqual(payload.get("total_tokens"), 10)
        self.assertEqual(payload.get("cached_tokens"), 4)

    def test_model_called_records_failover_attempts(self):
        usage = SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7)
        _, events, fake = self._run_create(
            [RuntimeError("model unavailable"), _response("ok", usage=usage)],
            model=["bad/model", "good/model"], purpose="intent")
        self.assertEqual([c["model"] for c in fake.completions.calls],
                         ["bad/model", "good/model"])
        self.assertEqual(len(events), 1)
        payload = events[0][1]
        self.assertIs(payload.get("ok"), True)
        self.assertEqual(payload.get("purpose"), "intent")
        self.assertEqual(payload.get("model"), "served/model")
        self.assertEqual(payload.get("requested_model"), "bad/model")
        self.assertEqual(payload.get("attempts"), 2)
        self.assertEqual(payload.get("failed_models"), ["bad/model"])

    def test_model_called_records_failure(self):
        _, events, _ = self._run_create(
            [TimeoutError("timed out"), RuntimeError("unavailable")],
            model=["a/model", "b/model"], purpose="planner")
        self.assertEqual(len(events), 1)
        payload = events[0][1]
        self.assertIs(payload.get("ok"), False)
        self.assertEqual(payload.get("purpose"), "planner")
        self.assertEqual(payload.get("attempts"), 2)
        self.assertEqual(payload.get("failed_models"), ["a/model", "b/model"])
        self.assertEqual(payload.get("error_type"), "RuntimeError")
        self.assertIsInstance(payload.get("latency_ms"), int)

    def test_intent_model_call_emits_once_not_twice(self):
        payload = ('{"intent":"chitchat","confidence":0.9,"slots":{},'
                   '"next_action":"commit","evidence":[{"quote":"hi","supports":"greet"}]}')
        fake = _FakeClient([_response(payload, model=mg.intent_model())])
        gateway = mg.ModelClient(primary=fake)
        events: list[tuple[str, dict]] = []

        def capture(event, **kwargs):
            events.append((event, kwargs))

        class _NoCache:
            def get(self, key):
                return None

            def set(self, key, value, ttl):
                return None

        q = f"hi {time.time_ns()}"
        with patch.object(mg, "journal_emit", side_effect=capture), \
                patch.object(rb, "ai_client", gateway), \
                patch.object(rb, "CACHE", _NoCache()), \
                patch.object(rb, "_model_blocked", lambda chat_id="": False), \
                patch.object(rb, "_langchain_text", AsyncMock(return_value=None)):
            out = asyncio.run(rb.classify_intent_llm(q, "测试", "u-obs"))
        self.assertTrue(str(out.get("source") or "").startswith("llm"))
        model_events = [e for e in events if e[0] == "model.called"]
        self.assertEqual(len(model_events), 1, f"意图调用只能有一条 model.called: {events}")
        self.assertEqual(model_events[0][1].get("purpose"), "intent")


class TestStageObservation(unittest.TestCase):
    def test_each_executed_stage_emits_timing_and_trace_totals(self):
        events: list[tuple[str, dict]] = []

        def capture(event, **kwargs):
            events.append((event, kwargs))

        async def were_stage(ctx):
            await asyncio.sleep(0.01)
            from app.agent_core.pipeline.decision import proceed
            return proceed()

        async def reply_stage(ctx):
            await asyncio.sleep(0.01)
            from app.agent_core.pipeline.decision import reply
            return reply("完成", "TEST")

        async def never_stage(ctx):
            raise AssertionError("计划阶段已答复，后续阶段不应执行")

        admission = AsyncMock(side_effect=were_stage)
        admission.__name__ = "_stage_admission"
        intent = AsyncMock(side_effect=were_stage)
        intent.__name__ = "_stage_intent"
        plan = AsyncMock(side_effect=reply_stage)
        plan.__name__ = "_stage_plan"
        coverage = AsyncMock(side_effect=never_stage)
        coverage.__name__ = "_stage_coverage"
        compose = AsyncMock(side_effect=never_stage)
        compose.__name__ = "_stage_compose"

        trace_data: dict = {}
        token = rb.TRACE_DATA.set(trace_data)
        try:
            with patch.object(rb, "journal_emit", side_effect=capture), \
                    patch.object(rb, "_stage_admission", admission), \
                    patch.object(rb, "_stage_intent", intent), \
                    patch.object(rb, "_stage_plan", plan), \
                    patch.object(rb, "_stage_coverage", coverage), \
                    patch.object(rb, "_stage_compose", compose), \
                    patch.object(rb, "_send_turn_answer", AsyncMock(return_value=True)):
                asyncio.run(rb._handle_event_impl(
                    {"conversation_id": "cid-obs", "sender": "测试"}, "你好"))
        finally:
            rb.TRACE_DATA.reset(token)

        stage_events = [payload for event, payload in events
                        if event == "stage.completed"]
        self.assertEqual([p.get("stage") for p in stage_events],
                         ["admission", "intent", "plan"])
        for payload in stage_events:
            self.assertIsInstance(payload.get("latency_ms"), int)
            self.assertGreaterEqual(payload["latency_ms"], 0)
            self.assertIn(payload.get("action"), ("continue", "reply"))
        self.assertEqual(stage_events[-1].get("action"), "reply")
        self.assertEqual(stage_events[-1].get("tag"), "TEST")
        self.assertEqual(set(trace_data.get("stages", {})),
                         {"admission", "intent", "plan"})
        self.assertEqual(coverage.await_count, 0)
        self.assertEqual(compose.await_count, 0)

    def test_turn_completed_carries_stage_totals(self):
        events: list[tuple[str, dict]] = []

        def capture(event, **kwargs):
            events.append((event, kwargs))

        async def fake_impl(evt, question):
            rb._trace_ctx()["stages"] = {"admission": 3, "plan": 17}

        with patch.object(rb, "journal_emit", side_effect=capture), \
                patch.object(rb, "_handle_event_impl", side_effect=fake_impl), \
                patch.object(rb, "emit_trigger"), \
                patch.object(rb, "record_request"), \
                patch.object(rb.BUS, "publish"):
            asyncio.run(rb.handle_event(
                {"conversation_id": "cid-obs", "sender": "测试"}, "你好"))
        completed = [payload for event, payload in events
                     if event == "turn.completed"]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0].get("stages"),
                         {"admission": 3, "plan": 17})


class TestTraceIntentCoverage(unittest.TestCase):
    """P4（2026-12-22）：任何结束回合的阶段出口都必须留下可解释的 intent。

    取证：request_traces.intent 有 13.4% 为空，真实根因是准入阶段的确定性出口
    （禅道/MR/代聊/打卡/隐私拒答/写确认）——这些回合不进意图阶段，从没有过意图。
    """

    def _ctx(self, question: str = "开启代聊"):
        return rb._TurnState(
            evt={"conversation_id": "cid-p4", "sender": "张三",
                 "sender_open_dingtalk_id": "oid-1"},
            question=question, chat_id="cid-p4", is_dm=False, sender="张三",
            sender_id="oid-1", admin=False, media_only=False, raw_text=question,
            deadline=time.monotonic() + 60)

    def test_admission_exit_records_exit_intent(self):
        ctx = self._ctx()
        data: dict = {}
        token = rb.TRACE_DATA.set(data)
        try:
            with patch.object(rb, "send_reply", AsyncMock(return_value=True)), \
                    patch.object(rb, "is_group_allowed", MagicMock(return_value=True)), \
                    patch.object(rb, "record_history"):
                decision = asyncio.run(rb._run_stage(
                    "admission", rb._stage_admission, ctx))
        finally:
            rb.TRACE_DATA.reset(token)
        self.assertTrue(decision.done)
        self.assertTrue(str(data.get("intent") or "").startswith("exit:"))
        self.assertEqual(data.get("intent_source"), "stage_exit")

    def test_model_intent_is_never_overwritten(self):
        from app.agent_core.pipeline.decision import Decision

        ctx = self._ctx()
        data: dict = {"intent": "chitchat", "intent_source": "llm"}
        token = rb.TRACE_DATA.set(data)
        try:
            async def _stop_stage(_ctx):
                return Decision("stop", tag="SHOULD-NOT-OVERWRITE")

            asyncio.run(rb._run_stage("admission", _stop_stage, ctx))
        finally:
            rb.TRACE_DATA.reset(token)
        self.assertEqual(data.get("intent"), "chitchat")
        self.assertEqual(data.get("intent_source"), "llm")


if __name__ == "__main__":
    unittest.main()
