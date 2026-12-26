# -*- coding: utf-8 -*-
"""智能结束会话：模型槽位 + 会话状态机资格裁决 + 挂起澄清边界。"""
from __future__ import annotations

import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from app.agent_core import conversation_session as cs
from app.agent_core import pending_action
from app.agent_core.pipeline import decision as pdec
from app.runtime import reply_bot


def _vr():
    return {"accepted": False, "intent": "", "score": 0.0, "margin": 0.0,
            "reason": "below_threshold", "backend": "local", "candidates": []}


def _model_intent(slots: dict, intent: str = "general", **extra) -> dict:
    data = {"intent": intent, "goal": "结束会话", "confidence": 0.95,
            "source": "llm", "slots": slots, "sub_questions": [],
            "evidence": [], "competing_intents": [], "plan": [],
            "next_action": "commit"}
    data.update(extra)
    return data


def _ctx(cid: str, content: str):
    evt = {"conversation_id": cid, "sender": "张三",
           "sender_open_dingtalk_id": "u1", "content": content}
    return evt, reply_bot._TurnState(
        evt=evt, question=content, chat_id=cid, is_dm=False,
        sender="张三", sender_id="u1", admin=False, media_only=False,
        raw_text=content, deadline=time.monotonic() + 60)


class SmartEndDecisionTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self.cid = f"cid-smart-end-{time.time_ns()}"
        self.base = time.time()

    def tearDown(self) -> None:
        cs.clear_all()

    def test_evaluate_end_requires_active_with_turns_and_no_task(self) -> None:
        end_intent = {"intent": "chitchat", "next_action": "commit", "plan": [],
                      "slots": {"session_control": "end"}}
        cs.activate(self.cid, "张三", "u1", now=self.base)
        d0 = cs.evaluate_end(self.cid, "张三", "u1", end_intent,
                             now=self.base + 1)
        self.assertEqual((d0.action, d0.reason), ("ignore", "no_turns"))
        cs.record_turn(self.cid, "张三", "问题", "回答", now=self.base + 2)
        d1 = cs.evaluate_end(self.cid, "张三", "u1", end_intent,
                             now=self.base + 3)
        self.assertEqual((d1.action, d1.reason), ("end", "semantic"))
        # 无活跃会话：忽略槽位（不能回「没有会话」）
        d2 = cs.evaluate_end(self.cid, "李四", "u2", end_intent,
                             now=self.base + 3)
        self.assertEqual((d2.action, d2.reason), ("ignore", "inactive"))
        # 有其它任务/计划/澄清需求：拒绝结束并剥槽位
        bad_cases = (
            ({"intent": "multi_task", "next_action": "commit", "plan": [],
              "slots": {"session_control": "end", "subtasks": ["a", "b"]}}, "multi_task"),
            ({"intent": "general", "next_action": "commit",
              "plan": [{"step": 1, "action": "probe_data",
                        "purpose": "查人", "input": {"tool": "contacts"}}],
              "slots": {"session_control": "end"}}, "has_plan"),
            ({"intent": "general", "next_action": "commit", "plan": [],
              "need_clarify": True, "slots": {"session_control": "end"}},
             "need_clarify"),
        )
        for intent, reason in bad_cases:
            got = cs.evaluate_end(self.cid, "张三", "u1", intent,
                                  now=self.base + 4)
            self.assertEqual((got.action, got.reason), ("reject", reason), reason)
        silent_intent = {"intent": "chitchat", "next_action": "commit", "plan": [],
                         "slots": {"session_control": "silent_end"}}
        silent = cs.evaluate_end(self.cid, "张三", "u1", silent_intent,
                                 now=self.base + 4)
        self.assertEqual((silent.action, silent.reason),
                         ("silent_end", "not_addressed"))
        disabled = cs.evaluate_end(self.cid, "张三", "u1", end_intent,
                                   now=self.base + 5, enabled=False)
        self.assertEqual((disabled.action, disabled.reason),
                         ("ignore", "smart_end_disabled"))

    def test_end_reason_and_prompt_state(self) -> None:
        cs.activate(self.cid, "张三", "u1", now=self.base)
        cs.record_turn(self.cid, "张三", "问题", "回答", now=self.base + 1)
        self.assertIn("活跃", cs.prompt_state(self.cid, "张三", now=self.base + 2))
        self.assertIn("1 轮", cs.prompt_state(self.cid, "张三", now=self.base + 2))
        with patch.object(cs, "journal_emit") as emit:
            self.assertTrue(cs.end(self.cid, "张三", "u1",
                                   now=self.base + 3, reason="semantic"))
        ev = [c for c in emit.call_args_list
              if c.args and c.args[0] == "session.ended"]
        self.assertEqual(ev[-1].kwargs.get("end"), "semantic")
        self.assertEqual(ev[-1].kwargs.get("turns"), 1)
        self.assertEqual(cs.prompt_state(self.cid, "张三"), "无活跃会话")


class SmartEndStageTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        pending_action.clear_all()
        self.cid = f"cid-smart-stage-{time.time_ns()}"

    def tearDown(self) -> None:
        cs.clear_all()
        pending_action.clear_all()
        for key in list(reply_bot.pending_clarifies.keys()):
            if key.startswith(self.cid):
                reply_bot.pending_clarifies.pop(key, None)

    def test_semantic_end_replies_clears_pending_and_marks_trace(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt, ctx = _ctx(self.cid, "好的，没别的事了，谢谢")
        reply_bot._park_text_clarify(evt, "旧澄清")
        model_intent = _model_intent(
            {"session_control": "end", "casual_mode": "social"}, "chitchat")
        with patch.object(reply_bot, "semantic_route", return_value=_vr()), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(cs, "journal_emit") as emit:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, "reply")
        self.assertEqual(decision.tag, "SESSION-END")
        self.assertIn("先到这里", decision.answer)
        self.assertEqual(evt.get("_session_end"), "semantic")
        self.assertFalse(cs.is_active(self.cid, "张三"))
        self.assertEqual([c.kwargs.get("end") for c in emit.call_args_list
                          if c.args and c.args[0] == "session.ended"], ["semantic"])
        status, _pend = reply_bot._peek_pending_clarify(self.cid, "u1")
        self.assertEqual(status, "none")

    def test_inactive_end_slot_ignored_and_stripped(self) -> None:
        evt, ctx = _ctx(self.cid, "谢谢")
        model_intent = _model_intent({"session_control": "end"})
        with patch.object(reply_bot, "semantic_route", return_value=_vr()), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(reply_bot, "journal_emit") as emit:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, pdec.CONTINUE)
        self.assertNotIn("_session_end", evt)
        self.assertNotIn("session_control", model_intent["slots"])
        skipped = [c.kwargs for c in emit.call_args_list
                   if c.args and c.args[0] == "session.end_skipped"]
        self.assertTrue(skipped and skipped[0].get("reason") == "inactive")

    def test_plan_rejects_semantic_end_and_keeps_session(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt, ctx = _ctx(self.cid, "谢谢，再帮我查一下张三")
        model_intent = _model_intent(
            {"session_control": "end"},
            plan=[{"step": 1, "action": "probe_data", "purpose": "查人",
                   "input": {"tool": "contacts", "scope": "search", "name": "张三"}}])
        with patch.object(reply_bot, "semantic_route", return_value=_vr()), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(reply_bot, "journal_emit") as emit:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, pdec.CONTINUE)
        self.assertTrue(cs.is_active(self.cid, "张三"))
        self.assertNotIn("session_control", model_intent["slots"])
        skipped = [c.kwargs for c in emit.call_args_list
                   if c.args and c.args[0] == "session.end_skipped"]
        self.assertTrue(skipped and skipped[0].get("reason") == "has_plan")

    def test_pending_clarify_closing_not_merged_but_normal_answer_merges(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt_close, _ = _ctx(self.cid, "算了，不用查了")
        reply_bot._park_text_clarify(evt_close, "旧澄清")
        queue: asyncio.Queue = asyncio.Queue()
        out = reply_bot._consume_pending_clarify(evt_close, queue)
        self.assertEqual(out, "")
        self.assertTrue(queue.empty())
        status, _pend = reply_bot._peek_pending_clarify(self.cid, "u1")
        self.assertEqual(status, "none")

        evt_ans, _ = _ctx(self.cid, "补充一下，是研发中心")
        reply_bot._park_text_clarify(evt_ans, "旧澄清")
        out2 = reply_bot._consume_pending_clarify(evt_ans, queue)
        self.assertEqual(out2, "enqueued")
        _evt, merged = queue.get_nowait()
        self.assertIn("研发中心", merged)

    def test_silent_end_ends_session_without_reply_or_renew(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt, ctx = _ctx(self.cid, "哈哈哈你俩太逗了，酸辣土豆丝也行")
        evt["_session_trigger"] = "followup"
        model_intent = _model_intent(
            {"session_control": "silent_end", "casual_mode": "social"}, "chitchat")
        with patch.object(reply_bot, "semantic_route", return_value=_vr()), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(reply_bot, "maybe_answer_casual_chat",
                             AsyncMock(side_effect=AssertionError("不应作答"))) as casual, \
                patch.object(cs, "followup") as renew, \
                patch.object(cs, "journal_emit") as emit:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, pdec.STOP)
        self.assertEqual(decision.reason, "session_silent_end")
        casual.assert_not_awaited()
        renew.assert_not_called()
        self.assertFalse(cs.is_active(self.cid, "张三"))
        self.assertEqual(evt.get("_session_end"), "silent")
        self.assertNotIn("session_control", model_intent["slots"])
        ended = [c.kwargs for c in emit.call_args_list
                 if c.args and c.args[0] == "session.ended"]
        self.assertTrue(ended and ended[0].get("end") == "silent")

    def test_followup_bot_addressed_renews_and_continues(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt, ctx = _ctx(self.cid, "那失败原因呢")
        evt["_session_trigger"] = "followup"
        model_intent = _model_intent({}, "general")
        with patch.object(reply_bot, "semantic_route", return_value=_vr()), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(cs, "followup", return_value=True) as renew:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, pdec.CONTINUE)
        renew.assert_called_once_with(self.cid, "张三", "u1")
        self.assertTrue(cs.is_active(self.cid, "张三"))

    def test_followup_vector_always_defers_to_model(self) -> None:
        from app.agent_core import intent_admission
        vr = {"accepted": True, "intent": "chitchat", "score": 0.99,
              "margin": 0.5, "reason": "ok", "matched_example": "谢谢"}
        verdict = intent_admission.check("哈哈哈", vr, session_followup=True)
        self.assertEqual(verdict.action, intent_admission.DEFER)
        self.assertEqual(verdict.reason, intent_admission.SESSION_FOLLOWUP_REASON)
        self.assertEqual(verdict.evidence.get("session_trigger"), "followup")
        self.assertEqual(cs.normalize_session_control(" SILENT_END "), "silent_end")
        self.assertEqual(cs.normalize_session_control("someone"), "")

    def test_pending_clarify_fixed_end_command_not_merged(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        evt, _ = _ctx(self.cid, "结束会话")
        reply_bot._park_text_clarify(evt, "旧澄清")
        queue: asyncio.Queue = asyncio.Queue()
        self.assertEqual(reply_bot._consume_pending_clarify(evt, queue), "")
        self.assertTrue(queue.empty())
        # 固定命令优先：挂起留给准入落点清（不在这里并回原问题）
        status, _pend = reply_bot._peek_pending_clarify(self.cid, "u1")
        self.assertEqual(status, "ok")


if __name__ == "__main__":
    unittest.main()
