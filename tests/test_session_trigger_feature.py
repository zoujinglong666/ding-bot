# -*- coding: utf-8 -*-
"""会话式触发（首次 @ 开启会话，活跃会话内同人免 @ 续聊）回归用例。"""
from __future__ import annotations

import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from app.agent_core import conversation_session as cs
from app.agent_core.content_semantics import analyze_content
from app.agent_core.gateway.inbound import InboundGateway
from app.runtime import reply_bot


class SessionLifecycleTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self.cid = f"cid-session-{time.time_ns()}"

    def tearDown(self) -> None:
        cs.clear_all()

    def test_activate_followup_isolate_and_end(self) -> None:
        base = time.time()
        with patch.object(cs, "journal_emit") as emit:
            rec = cs.activate(self.cid, "张三", "u1", now=base)
            self.assertEqual(rec["turns"], [])
            self.assertTrue(cs.followup(self.cid, "张三", "u1", now=base + 10))
            events = [c for c in emit.call_args_list
                      if c.args and c.args[0] == "session.active"]
            self.assertEqual([c.kwargs.get("trigger") for c in events],
                             ["mention", "followup"])
            # 同群其他人、其他群都不共享会话。
            self.assertFalse(cs.is_active(self.cid, "李四"))
            self.assertFalse(cs.is_active(self.cid + "-other", "张三"))
            self.assertTrue(cs.end(self.cid, "张三", "u1", now=base + 20))
            self.assertFalse(cs.is_active(self.cid, "张三"))
            self.assertFalse(cs.end(self.cid, "张三", "u1"))
            ended = [c for c in emit.call_args_list
                     if c.args and c.args[0] == "session.ended"]
            self.assertEqual(len(ended), 1)
            self.assertEqual(ended[0].kwargs.get("end"), "manual")

    def test_timeout_requires_new_mention(self) -> None:
        cs.activate(self.cid, "张三", "u1", now=1000.0)
        now = 1000.0 + cs.SESSION_IDLE_TTL_SEC + 1
        with patch.object(cs, "journal_emit") as emit:
            self.assertFalse(cs.followup(self.cid, "张三", "u1", now=now))
            self.assertEqual([c.kwargs.get("end") for c in emit.call_args_list
                              if c.args and c.args[0] == "session.ended"],
                             ["timeout"])
        rec = cs.activate(self.cid, "张三", "u1", now=now + 1)
        self.assertEqual(rec["turns"], [])

    def test_probe_followup_does_not_renew_until_confirmed(self) -> None:
        base = time.time()
        cs.activate(self.cid, "张三", "u1", now=base)
        self.assertTrue(cs.probe_followup(self.cid, "张三", now=base + 100))
        rec = cs.get_active(self.cid, "张三", now=base + 100)
        self.assertAlmostEqual(rec["expires_at"], base + cs.SESSION_IDLE_TTL_SEC)
        self.assertTrue(cs.followup(self.cid, "张三", "u1", now=base + 100))
        rec2 = cs.get_active(self.cid, "张三", now=base + 100)
        self.assertAlmostEqual(rec2["expires_at"],
                               base + 100 + cs.SESSION_IDLE_TTL_SEC)

    def test_context_isolated_by_session_and_records_turns(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        reply_bot.record_history(self.cid, "张三 问：第一问", "第一答", "张三")
        ctx = reply_bot._recent_context(self.cid, "张三")
        self.assertIn("第一问", ctx)
        self.assertIn("第一答", ctx)
        self.assertEqual(len(cs.get_active(self.cid, "张三")["turns"]), 1)
        cs.end(self.cid, "张三", "u1")
        # 结束后不注入旧会话上下文；无活跃会话时保留旧历史回落。
        self.assertNotIn("第一问", cs.render_context(self.cid, "张三"))
        # 新会话看不到旧会话短期上下文。
        cs.activate(self.cid, "张三", "u1")
        self.assertEqual(cs.render_context(self.cid, "张三"), "")


class SessionTriggerGatewayTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self.cid = f"cid-trigger-{time.time_ns()}"
        self.events: set[str] = set()

        def mark_seen(event_id: str) -> bool:
            if not event_id:
                return True
            if event_id in self.events:
                return False
            self.events.add(event_id)
            return True

        self.gw = InboundGateway(
            group_ids=[self.cid],
            robot_name="智能小助手",
            same_group=lambda a, b: a == b,
            mark_seen=mark_seen,
            quoted_question=lambda q, evt: q,
            extract_question=reply_bot.extract_question,
            clean_text=reply_bot.clean_text,
            is_redpacket_msg=lambda evt: False,
            fixed_command=reply_bot.fixed_group_command,
            accepts_reply=reply_bot._accepts_pending_reply,
            is_bot_evt=lambda evt: False,
            session_activate=reply_bot._session_activate_cb,
            session_followup=reply_bot._session_followup_cb,
            mentions_others_only=reply_bot.mentions_others_only,
        )

    def tearDown(self) -> None:
        cs.clear_all()

    def _evt(self, content: str, *, sender: str = "张三", sid: str = "u1",
             eid: str = "e1") -> dict:
        return {"event_id": eid, "conversation_id": self.cid, "sender": sender,
                "sender_open_dingtalk_id": sid, "content": content}

    def test_mention_opens_session_and_followup_needs_no_mention(self) -> None:
        with patch.object(reply_bot, "SESSION_FOLLOWUP_ENABLED", True):
            ok, q = self.gw.fast_path_ok(self._evt("@智能小助手 帮我查构建", eid="e1"))
            self.assertTrue(ok)
            self.assertEqual(q, "帮我查构建")
            self.assertTrue(cs.is_active(self.cid, "张三"))
            ok, q = self.gw.fast_path_ok(self._evt("那失败原因呢", eid="e2"))
            self.assertTrue(ok)
            self.assertEqual(q, "那失败原因呢")
            # 只 @ 别人即使本人有活跃会话也不触发。
            ok, _ = self.gw.fast_path_ok(self._evt("@李四 你来看下", eid="e3"))
            self.assertFalse(ok)
            # 其他人普通消息不入会话。
            ok, _ = self.gw.fast_path_ok(
                self._evt("我看看", sender="李四", sid="u2", eid="e4"))
            self.assertFalse(ok)

    def test_followup_switch_off_requires_mention_again(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        with patch.object(reply_bot, "SESSION_FOLLOWUP_ENABLED", False):
            # 免 @ 关闭后，后续消息即使有活跃会话也必须重新 @。
            ok, _ = self.gw.fast_path_ok(self._evt("那失败原因呢", eid="e-sf1"))
            self.assertFalse(ok)
            # 首次/重新 @ 仍可触发，并继续沿用活跃会话上下文。
            ok2, q2 = self.gw.fast_path_ok(
                self._evt("@智能小助手 帮我查构建", eid="e-sf2"))
            self.assertTrue(ok2)
            self.assertEqual(q2, "帮我查构建")
            self.assertTrue(cs.is_active(self.cid, "张三"))

    def test_fixed_command_wins_and_end_is_pure_command(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        ok, q = self.gw.fast_path_ok(self._evt("结束会话", eid="e1"))
        self.assertTrue(ok)
        self.assertEqual(q, "结束会话")
        self.assertTrue(cs.is_active(self.cid, "张三"))
        self.assertEqual(reply_bot.fixed_group_command("结束会话"), "结束会话")
        self.assertEqual(reply_bot.fixed_group_command("帮我结束会话并总结"), "")


class SessionIntentAndClarifyTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self.cid = f"cid-intent-{time.time_ns()}"

    def tearDown(self) -> None:
        cs.clear_all()
        for key in list(reply_bot.pending_clarifies.keys()):
            if key.startswith(self.cid):
                reply_bot.pending_clarifies.pop(key, None)

    def test_session_control_end_replies_and_clears_pending(self) -> None:
        cs.activate(self.cid, "张三", "u1")
        cs.record_turn(self.cid, "张三", "旧问题", "旧回答")
        evt = {"conversation_id": self.cid, "sender": "张三",
               "sender_open_dingtalk_id": "u1", "content": "结束会话"}
        reply_bot._park_text_clarify(evt, "旧澄清")
        ctx = reply_bot._TurnState(
            evt=evt, question="结束会话", chat_id=self.cid, is_dm=False,
            sender="张三", sender_id="u1", admin=False, media_only=False,
            raw_text="结束会话", deadline=time.monotonic() + 60)
        vr = {"accepted": False, "intent": "", "score": 0.0, "margin": 0.0,
              "reason": "below_threshold", "backend": "local", "candidates": []}
        model_intent = {"intent": "general", "goal": "结束会话", "confidence": 0.9,
                        "source": "llm", "slots": {"session_control": "end"},
                        "sub_questions": [], "evidence": [],
                        "competing_intents": [], "plan": []}
        with patch.object(reply_bot, "semantic_route", return_value=vr), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(cs, "journal_emit") as emit:
            decision = asyncio.run(reply_bot._stage_intent(ctx))
        self.assertEqual(decision.action, "reply")
        self.assertEqual(decision.tag, "SESSION-END")
        self.assertIn("先到这里", decision.answer)
        self.assertFalse(cs.is_active(self.cid, "张三"))
        self.assertEqual([c.kwargs.get("end") for c in emit.call_args_list
                          if c.args and c.args[0] == "session.ended"], ["semantic"])
        self.assertNotIn(self.cid, reply_bot.pending_clarifies)

    def test_clarify_isolates_two_users_in_same_group(self) -> None:
        evt_a = {"conversation_id": self.cid, "sender": "张三",
                 "sender_open_dingtalk_id": "u1", "sender_id": "u1"}
        evt_b = {"conversation_id": self.cid, "sender": "李四",
                 "sender_open_dingtalk_id": "u2", "sender_id": "u2"}
        reply_bot._park_text_clarify(evt_a, "张三的原问题")
        reply_bot._park_text_clarify(evt_b, "李四的原问题")
        queue: asyncio.Queue = asyncio.Queue()
        out_a = reply_bot._consume_pending_clarify(dict(evt_a, content="补充A"), queue)
        self.assertEqual(out_a, "enqueued")
        evt_merged, merged_a = queue.get_nowait()
        self.assertIn("张三的原问题", merged_a)
        self.assertIn("补充A", merged_a)
        queue2: asyncio.Queue = asyncio.Queue()
        out_b = reply_bot._consume_pending_clarify(dict(evt_b, content="补充B"), queue2)
        self.assertEqual(out_b, "enqueued")
        _, merged_b = queue2.get_nowait()
        self.assertIn("李四的原问题", merged_b)
        self.assertIn("补充B", merged_b)

    def test_other_users_active_followup_not_swallowed_by_pending_clarify(self) -> None:
        evt_a = {"conversation_id": self.cid, "sender": "张三",
                 "sender_open_dingtalk_id": "u1", "sender_id": "u1"}
        reply_bot._park_text_clarify(evt_a, "张三的原问题")
        cs.activate(self.cid, "李四", "u2")
        queue: asyncio.Queue = asyncio.Queue()
        evt_b = {"conversation_id": self.cid, "sender": "李四",
                 "sender_open_dingtalk_id": "u2", "content": "李四继续聊"}
        self.assertEqual(reply_bot._consume_pending_clarify(evt_b, queue), "")
        self.assertTrue(queue.empty())
        # 张三的挂起仍在，李四不会消费它。
        status, pend = reply_bot._peek_pending_clarify(self.cid, "u1")
        self.assertEqual(status, "ok")
        self.assertEqual(pend["original"], "张三的原问题")


class SessionFollowupSwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self._saved = reply_bot.SESSION_FOLLOWUP_ENABLED

    def tearDown(self) -> None:
        reply_bot.SESSION_FOLLOWUP_ENABLED = self._saved
        cs.clear_all()

    def test_switch_commands_parsed_only_in_content_semantics(self) -> None:
        self.assertEqual(analyze_content("开启会话免艾特").command, "session_followup:on")
        self.assertEqual(analyze_content("关闭免艾特").command, "session_followup:off")
        self.assertEqual(analyze_content("会话续聊状态").command,
                         "session_followup:status")
        self.assertEqual(analyze_content("帮我结束会话并总结").command, "")

    def test_admin_can_toggle_and_non_admin_is_denied(self) -> None:
        reply_bot.SESSION_FOLLOWUP_ENABLED = True
        semantics = analyze_content("关闭会话免艾特")
        with patch.object(reply_bot, "_write_runtime_state") as write, \
                patch.object(reply_bot, "compose_turn",
                             AsyncMock(return_value=True)) as compose:
            handled = asyncio.run(reply_bot.maybe_handle_session_followup_command(
                "cid-switch", "管理员", "u1", "关闭会话免艾特", True, semantics))
            self.assertTrue(handled)
            self.assertFalse(reply_bot.SESSION_FOLLOWUP_ENABLED)
            write.assert_called_with(session_followup_enabled=False)
            self.assertEqual(compose.await_count, 1)

            # 非管理员不能改状态
            reply_bot.SESSION_FOLLOWUP_ENABLED = True
            denied_sem = analyze_content("关闭会话免艾特")
            handled2 = asyncio.run(reply_bot.maybe_handle_session_followup_command(
                "cid-switch", "普通成员", "u2", "关闭会话免艾特", False, denied_sem))
            self.assertTrue(handled2)
            self.assertTrue(reply_bot.SESSION_FOLLOWUP_ENABLED)
            self.assertEqual(compose.await_count, 2)


class SessionCatchupTest(unittest.TestCase):
    def setUp(self) -> None:
        cs.clear_all()
        self.cid = f"cid-catchup-{time.time_ns()}"

    def tearDown(self) -> None:
        cs.clear_all()

    def test_catchup_allows_active_followup_but_ignores_plain_chat(self) -> None:
        queue: asyncio.Queue = asyncio.Queue()
        # 无活跃会话的普通群聊不补投、不标记已见。
        reply_bot._process_catchup_messages(self.cid, [{
            "messageId": f"plain-{time.time_ns()}", "sender": "张三",
            "senderId": "u1", "text": "随便聊聊"}], queue)
        self.assertTrue(queue.empty())
        # 活跃会话内同人免 @ 续聊可补投（需打开会话免艾特开关）。
        cs.activate(self.cid, "张三", "u1")
        mid = f"follow-{time.time_ns()}"
        with patch.object(reply_bot, "SESSION_FOLLOWUP_ENABLED", True):
            reply_bot._process_catchup_messages(self.cid, [{
                "messageId": mid, "sender": "张三",
                "senderId": "u1", "text": "继续刚才的"}], queue)
        enq_evt, question = queue.get_nowait()
        self.assertEqual(enq_evt["message_id"], mid)
        self.assertEqual(question, "继续刚才的")


if __name__ == "__main__":
    unittest.main()
