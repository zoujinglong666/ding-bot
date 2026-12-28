# -*- coding: utf-8 -*-
"""待确认写操作：模型说「确认要发送吗？」必须真的有动作可续。

2026-12-15 事故：模型问了「确认要向陈潘发送吗？」，用户回「确认」，
系统里没有任何待执行动作——那句话只是历史里的一行文本，于是「确认」
被意图模型当成通用问题，最后被构建日志快路径答成了 Jenkins 控制台。

这里守五件事：
1) 应答词只有一处解释（整句锚定），没有挂起项时不把闲聊的「好的」当确认；
2) 模型调用写工具先挂起、不执行，并回一句带具体内容的确认问句；
3) 用户回「确认」执行同一次调用（校验/审计/去重照旧），回「取消」不执行；
4) 没有挂起项时如实说「现在没有待确认的操作」，不落到别的快路径；
5) 确认应答免 @ / 免 `/`，但只对该用户、只在挂起有效期内生效。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import dm_entry  # noqa: E402
from app.runtime import reply_bot  # noqa: E402
from app.agent_core import pending_action  # noqa: E402
from app.agent_core.gateway.inbound import InboundGateway  # noqa: E402

_SENT_OK = '{"failedCount":0,"actionCount":1}'
_DM_CTX = {"chat_id": "cid-pending", "sender": "邹京龙", "sender_id": "u-admin",
           "question": "私聊陈潘告诉他今天晚上打球"}


def _runner(coro):
    return asyncio.run(coro)


class AckKindTest(unittest.TestCase):
    """应答词唯一解释点：整句锚定，宽松说法只在有挂起项时成立。"""

    def test_strict_confirm_words(self):
        for text in ("确认", "确认。", "确认发送", "确认执行", "确定", "执行", "发吧"):
            self.assertEqual(pending_action.ack_kind(text), "confirm", text)

    def test_loose_confirm_needs_pending(self):
        for text in ("好的", "好", "可以", "行", "ok"):
            self.assertEqual(pending_action.ack_kind(text), "", text)
            self.assertEqual(pending_action.ack_kind(text, pending=True), "confirm", text)

    def test_cancel_only_with_pending(self):
        self.assertEqual(pending_action.ack_kind("取消"), "")
        self.assertEqual(pending_action.ack_kind("取消", pending=True), "cancel")
        self.assertEqual(pending_action.ack_kind("不发了", pending=True), "cancel")

    def test_sentence_with_content_is_not_ack(self):
        for text in ("确认一下陈潘的部门", "确认一下今天谁发言最多", "好的帮我查下文档"):
            self.assertEqual(pending_action.ack_kind(text, pending=True), "", text)


class ParkTest(unittest.TestCase):
    """模型调用写工具 → 先挂起，绝不直接执行。"""

    def setUp(self):
        pending_action.clear_all()
        # 假设在管理员私聊控制台里：确认问句可以说清收件人与正文
        dm_entry.clear()
        dm_entry.register("cid-pending", "u-admin")
        self.calls: list = []

        async def fake_dws(args, timeout=60, stdin_text=None):
            self.calls.append(list(args))
            return _SENT_OK

        async def fake_resolve(name, ctx):
            return name

        self._patches = [
            patch.object(reply_bot, "ADMIN_IDS", ["u-admin"]),
            patch.object(reply_bot, "OWNER_IDS", ["u-admin"]),
            patch.object(reply_bot, "run_dws", fake_dws),
            patch.object(reply_bot, "_resolve_dm_name", fake_resolve),
        ]
        for p in self._patches:
            p.start()
        reply_bot._WRITE_SEEN.clear()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        reply_bot._WRITE_SEEN.clear()
        dm_entry.clear()
        pending_action.clear_all()

    def _send_dm(self, text="今天晚上打球", ctx=None):
        return _runner(reply_bot._run_tool_impl(
            "send_dm", {"name": "陈潘", "text": text}, dict(ctx or _DM_CTX)))

    def test_model_call_is_parked_not_executed(self):
        answer, struct = self._send_dm()
        self.assertIsNone(struct, "挂起阶段不能产出事实证据")
        self.assertIn("确认要", answer)
        self.assertIn("今天晚上打球", answer, "确认问句必须说清要发什么")
        self.assertEqual(self.calls, [], "未确认就真的发出去了")

        rec = pending_action.load("cid-pending", "u-admin", "邹京龙")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["status"], "pending")
        self.assertEqual(rec["tool"], "send_dm")

    def test_confirm_executes_the_same_call(self):
        ask, _ = self._send_dm()
        self.assertIn("确认要", ask)
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-pending", "邹京龙", "u-admin", "确认"))
        self.assertEqual(reply, "已私聊发送成功")
        self.assertEqual(len(self.calls), 1, "确认后应当真的执行一次")
        self.assertEqual(pending_action.load(
            "cid-pending", "u-admin", "邹京龙")["status"], "confirmed")

    def test_second_confirm_does_not_resend(self):
        self._send_dm()
        _runner(reply_bot.maybe_handle_pending_action(
            "cid-pending", "邹京龙", "u-admin", "确认"))
        again = _runner(reply_bot.maybe_handle_pending_action(
            "cid-pending", "邹京龙", "u-admin", "确认"))
        self.assertIn("已经确认执行过", again)
        self.assertEqual(len(self.calls), 1, "重复确认导致重复发送")

    def test_cancel_does_not_execute(self):
        self._send_dm()
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-pending", "邹京龙", "u-admin", "取消"))
        self.assertIn("已取消", reply)
        self.assertEqual(self.calls, [], "取消后仍然发出了")
        self.assertEqual(pending_action.load(
            "cid-pending", "u-admin", "邹京龙")["status"], "cancelled")

    def test_confirmation_from_someone_else_does_not_execute(self):
        self._send_dm()
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-pending", "陈潘", "u-other", "确认"))
        # 2026-12-15：他人确认必须说清发起人，不再误导成「没有待确认的操作」
        self.assertIn("发起的，需要他本人回复「确认」", reply)
        self.assertNotIn("没有待确认的操作", reply)
        self.assertEqual(self.calls, [])
        self.assertEqual(pending_action.load(
            "cid-pending", "u-admin", "邹京龙")["status"], "pending")

    def test_other_pending_write_is_not_overwritten(self):
        first, _ = self._send_dm("今天晚上打球")
        second, _ = self._send_dm("明天早上开会")
        self.assertIn("确认要", first)
        self.assertIn("还有一个操作在等确认", second)
        rec = pending_action.load("cid-pending", "u-admin", "邹京龙")
        self.assertIn("今天晚上打球", pending_action.describe(rec),
                      "新动作把旧的静默覆盖了")

    def test_dry_run_is_not_parked(self):
        answer, struct = _runner(reply_bot._run_tool_impl(
            "send_dm", {"name": "陈潘", "text": "今天晚上打球", "dry_run": 1},
            dict(_DM_CTX)))
        self.assertIsNone(pending_action.load("cid-pending", "u-admin", "邹京龙"))
        self.assertEqual(len(self.calls), 1, "dry_run 也应该真的走一次预览")

    def test_react_answer_is_the_confirmation_question(self):
        """模型 ReAct 调写工具 → 本轮答案就是确认问句，不是模型自己编的话术。"""
        from unittest.mock import AsyncMock

        with patch.object(reply_bot, "_planner_needed", lambda q: False), \
                patch.object(reply_bot, "_plan_from_intent", lambda d, a: None), \
                patch.object(reply_bot, "fallback_plan_for_intent", lambda d: None), \
                patch.object(reply_bot, "_langchain_text", AsyncMock(return_value=(
                    '[TOOL] send_dm {"name":"陈潘","text":"今天晚上打球"}'))):
            answer, used = _runner(reply_bot.answer_with_tools(
                "cid-pending", "邹京龙", "私聊陈潘告诉他今天晚上打球",
                sender_id="u-admin"))
        self.assertTrue(used)
        self.assertIn("确认要", answer)
        self.assertIn("今天晚上打球", answer)
        self.assertEqual(self.calls, [], "挂起阶段就执行了")
        self.assertIsNotNone(pending_action.load("cid-pending", "u-admin", "邹京龙"))

    def test_confirm_contract_is_declared_in_registry(self):
        """需要确认的工具在契约里声明，执行器只读这一处（不另立白名单）。"""
        from app.agent_core.tool_spec import spec_from_registry

        for name in ("send_dm", "send_group_message", "trigger_build"):
            self.assertTrue(spec_from_registry(name, reply_bot.TOOL_REGISTRY)
                            .requires_confirmation, name)
        for name in ("search_chat", "jenkins_log", "memory_save"):
            self.assertFalse(spec_from_registry(name, reply_bot.TOOL_REGISTRY)
                             .requires_confirmation, name)


class MentionAllTest(unittest.TestCase):
    """艾特全群也是写操作：先挂起（确认问句由系统生成），确认后才真的 @ 全员。"""

    def setUp(self):
        pending_action.clear_all()
        self.sent: list[tuple[str, str]] = []

        async def fake_reply(chat_id, text):
            self.sent.append((chat_id, text))
            return True

        async def fake_roster(full):
            return ("cid-at", [
                {"name": "Carter（邹京龙）", "nick": "邹京龙"},
                {"name": "Felix（赖福彬）", "nick": "赖福彬"},
            ], [], True)

        async def fake_full(cid):
            return cid

        self._patches = [
            patch.object(reply_bot, "send_reply", fake_reply),
            patch.object(reply_bot, "_group_roster", fake_roster),
            patch.object(reply_bot, "resolve_full_cid", fake_full),
        ]
        for p in self._patches:
            p.start()
        reply_bot._WRITE_SEEN.clear()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        reply_bot._WRITE_SEEN.clear()
        pending_action.clear_all()

    def test_park_then_confirm_sends_once(self):
        ctx = {"chat_id": "cid-at", "sender": "邹京龙", "sender_id": "u-admin",
               "question": "艾特群里所有人 说新年快乐"}
        ask, struct = _runner(reply_bot._run_tool_impl(
            "send_group_message", {"mention_all": 1, "text": "新年快乐"}, dict(ctx)))
        self.assertIsNone(struct, "挂起阶段不能产出事实证据")
        self.assertIn("确认要", ask)
        self.assertIn("新年快乐", ask)
        self.assertEqual(self.sent, [], "未确认就真的发出去了")

        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-at", "邹京龙", "u-admin", "确认"))
        self.assertEqual(len(self.sent), 1)
        chat_id, text = self.sent[0]
        self.assertEqual(chat_id, "cid-at")
        self.assertIn("新年快乐", text)
        self.assertIn("@邹京龙", text)
        self.assertIn("@赖福彬", text)
        self.assertIn("已在本群艾特全体成员", reply)

        again = _runner(reply_bot.maybe_handle_pending_action(
            "cid-at", "邹京龙", "u-admin", "确认"))
        self.assertIn("已经确认执行过", again)
        self.assertEqual(len(self.sent), 1, "连点两次确认不能重复 @ 全员")

    def test_executable_action_skips_model_clarify(self):
        intent = {"intent": "action", "mode": "clarify", "missingSlots": [],
                  "slots": {"action": "mention_all", "message": "新年快乐"},
                  "plan": [{"step": 1, "input": {"tool": "send_group_message"}}]}
        self.assertTrue(reply_bot._clarify_is_executable(
            intent, "艾特群里所有人 说新年快乐"))


class GroupPrivacyTest(unittest.TestCase):
    """群里挂起的私聊动作：不复述收件人与正文（与「私聊成功后群聊只回确认」同口径）。"""

    def setUp(self):
        pending_action.clear_all()
        dm_entry.clear()

    def tearDown(self):
        dm_entry.clear()
        pending_action.clear_all()

    def test_group_park_hides_recipient_and_body(self):
        parked = pending_action.park(
            "cid-group-privacy", "邹京龙", "u-admin", "send_dm",
            {"name": "陈潘", "text": "今天晚上打球"},
            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-gp")
        self.assertIn("私聊发送一条消息", parked["question"])
        self.assertNotIn("陈潘", parked["question"])
        self.assertNotIn("今天晚上打球", parked["question"])
        self.assertIn("不在群里复述", parked["question"])
        # 取消回执同样不复述
        self.assertNotIn("陈潘", pending_action.describe(parked["record"]))

    def test_same_park_in_dm_console_shows_detail(self):
        dm_entry.register("cid-dm-privacy", "u-admin")
        parked = pending_action.park(
            "cid-dm-privacy", "邹京龙", "u-admin", "send_dm",
            {"name": "陈潘", "text": "今天晚上打球"},
            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-dp")
        self.assertIn("向陈潘私聊发送「今天晚上打球」", parked["question"])


class NoPendingTest(unittest.TestCase):
    """没有挂起项：如实说没有，不退化成「贴别的东西」。"""

    def setUp(self):
        pending_action.clear_all()

    def tearDown(self):
        pending_action.clear_all()

    def test_confirm_without_pending_is_honest(self):
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-none", "邹京龙", "u-admin", "确认"))
        self.assertIn("现在没有待确认的操作", reply)

    def test_polite_ack_without_pending_falls_through(self):
        for text in ("好的", "可以", "扫码登录"):
            self.assertIsNone(_runner(reply_bot.maybe_handle_pending_action(
                "cid-none", "邹京龙", "u-admin", text)), text)

    def test_quote_prefix_is_stripped(self):
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-none", "邹京龙", "u-admin", "[引用@陈潘] 明天上线前把接口文档补齐\n确认"))
        self.assertIn("现在没有待确认的操作", reply)


class EntryGateTest(unittest.TestCase):
    """确认应答免 @ / 免 `/`，但只对该用户、只在该会话的挂起有效期内。"""

    def setUp(self):
        pending_action.clear_all()
        self.gw = InboundGateway(
            ["cid-group"], "智能小助手", lambda a, b: a == b, lambda eid: True,
            lambda q, evt: q,
            lambda content: (content.split("@智能小助手", 1)[1].strip()
                             if "@智能小助手" in content else None),
            lambda text: text, lambda evt: False,
            accepts_reply=reply_bot._accepts_pending_reply)
        self.evt = {"content": "确认", "sender": "邹京龙",
                    "sender_open_dingtalk_id": "u-admin",
                    "conversation_id": "cid-group", "event_id": "ev-1"}

    def tearDown(self):
        pending_action.clear_all()

    def test_group_bare_confirm_needs_pending(self):
        ok, _q = self.gw.fast_path_ok(dict(self.evt))
        self.assertFalse(ok, "没有挂起项时，群里的「确认」不该惊动机器人")

        pending_action.park("cid-group", "邹京龙", "u-admin", "send_dm",
                            {"name": "陈潘", "text": "今天晚上打球"},
                            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-gw")
        ok, q = self.gw.fast_path_ok(dict(self.evt))
        self.assertTrue(ok, "挂了待确认动作后，本人回「确认」必须能进管线")
        self.assertEqual(q, "确认")

    def test_group_bare_confirm_ignores_other_members(self):
        pending_action.park("cid-group", "邹京龙", "u-admin", "send_dm",
                            {"name": "陈潘", "text": "今天晚上打球"},
                            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-gw2")
        ok, _q = self.gw.fast_path_ok({**self.evt, "sender": "陈潘",
                                       "sender_open_dingtalk_id": "u-other",
                                       "event_id": "ev-2"})
        self.assertFalse(ok)

    def test_group_bare_confirm_with_quote_block(self):
        pending_action.park("cid-group", "邹京龙", "u-admin", "send_dm",
                            {"name": "陈潘", "text": "今天晚上打球"},
                            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-gw3")
        ok, _q = self.gw.fast_path_ok({
            **self.evt, "event_id": "ev-3",
            "content": "[引用@陈潘] 明天上线前把接口文档补齐\n确认"})
        self.assertTrue(ok, "引用别人的话再回「确认」也应放行（引用只是上下文）")

    def test_group_content_question_is_not_bare_confirm(self):
        pending_action.park("cid-group", "邹京龙", "u-admin", "send_dm",
                            {"name": "陈潘", "text": "今天晚上打球"},
                            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-gw4")
        ok, _q = self.gw.fast_path_ok({
            **self.evt, "event_id": "ev-4", "content": "确认一下陈潘的部门"})
        self.assertFalse(ok, "带内容的提问不能被当成确认应答放行")

    def test_dm_bare_confirm_is_accepted(self):
        dm_entry.clear()
        dm_entry.register("cid-dm-pending", "u-admin")
        pending_action.park("cid-dm-pending", "邹京龙", "u-admin", "send_dm",
                            {"name": "陈潘", "text": "今天晚上打球"},
                            "私聊陈潘告诉他今天晚上打球", fingerprint="fp-dm")
        enqueued: list = []
        try:
            with patch.object(reply_bot, "ADMIN_IDS", ["u-admin"]), \
                    patch.object(reply_bot, "OWNER_IDS", []), \
                    patch.object(reply_bot, "enqueue_event",
                                 lambda _q, item: enqueued.append(item)):
                reply_bot._handle_direct_stream_event({
                    "type": "user_im_message_receive_o2o_all",
                    "content": "确认",
                    "sender": "邹京龙",
                    "sender_open_dingtalk_id": "u-admin",
                    "conversation_id": "cid-dm-pending",
                    "message_id": "mid-dm-confirm-1",
                }, None)
        finally:
            dm_entry.clear()
        self.assertEqual(len(enqueued), 1, "私聊里回「确认」被 `/` 前缀门槛挡住了")
        self.assertEqual(enqueued[0][1], "确认")


class BatchSendDmTest(unittest.TestCase):
    """批量私聊：names 一次挂起、一次确认后逐个发送，失败如实回报。"""

    def setUp(self):
        pending_action.clear_all()
        dm_entry.clear()
        dm_entry.register("cid-batch-dm", "u-admin")
        self.calls: list = []
        self.fail_names: set[str] = set()
        self._patches = [
            patch.object(reply_bot, "ADMIN_IDS", ["u-admin"]),
            patch.object(reply_bot, "OWNER_IDS", ["u-admin"]),
            patch.object(reply_bot, "_resolve_dm_name",
                         AsyncMock(side_effect=lambda name, _ctx: name)),
            patch.object(reply_bot, "_resolve_alias_name",
                         AsyncMock(return_value="")),
            patch.object(reply_bot, "run_dws", AsyncMock(side_effect=self._dws)),
        ]
        for p in self._patches:
            p.start()
        reply_bot._WRITE_SEEN.clear()

    def _dws(self, args, timeout=60, stdin_text=None):
        self.calls.append(list(args))
        if "--dry-run" in args:
            return '{"dry_run":true,"receiverOpenDingTalkId":"oid"}'
        target = str(args[args.index("--user-query") + 1])
        if target in self.fail_names:
            return '{"error":"user not found","message":"用户不存在"}'
        return _SENT_OK

    def tearDown(self):
        for p in self._patches:
            p.stop()
        reply_bot._WRITE_SEEN.clear()
        dm_entry.clear()
        pending_action.clear_all()

    def _ctx(self, question="私聊陈潘和赖福彬告诉他们今晚打球"):
        return {"chat_id": "cid-batch-dm", "sender": "邹京龙",
                "sender_id": "u-admin", "question": question}

    def test_contract_accepts_names_list_and_rejects_empty(self):
        ok, err, norm = reply_bot.TOOL_REGISTRY.validate_params(
            "send_dm", {"names": "陈潘、赖福彬", "text": "hi"})
        self.assertTrue(ok, err)
        self.assertEqual(norm["names"], ["陈潘", "赖福彬"])
        bad, msg, _ = reply_bot.TOOL_REGISTRY.validate_params(
            "send_dm", {"text": "hi"})
        self.assertFalse(bad)
        self.assertIn("name 或 names", msg)

    def test_batch_parks_once_then_confirm_sends_each_once(self):
        ctx = self._ctx()
        ask, struct = _runner(reply_bot._run_tool_impl(
            "send_dm", {"names": ["陈潘", "赖福彬"], "text": "今晚打球"}, ctx))
        self.assertIsNone(struct)
        self.assertIn("确认要", ask)
        self.assertIn("向陈潘、赖福彬私聊发送「今晚打球」", ask)
        self.assertEqual(self.calls, [], "挂起阶段不能发送")
        rec = pending_action.load("cid-batch-dm", "u-admin", "邹京龙")
        self.assertEqual(rec["args"]["names"], ["陈潘", "赖福彬"])
        self.assertEqual(rec["args"].get("name"), None)

        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-batch-dm", "邹京龙", "u-admin", "确认"))
        self.assertIn("已私聊发送成功", reply)
        self.assertIn("共 2 人", reply)
        self.assertEqual(len(self.calls), 2)
        targets = {c[c.index("--user-query") + 1] for c in self.calls}
        self.assertEqual(targets, {"陈潘", "赖福彬"})
        self.assertTrue(all("--yes" in c for c in self.calls))

        again = _runner(reply_bot.maybe_handle_pending_action(
            "cid-batch-dm", "邹京龙", "u-admin", "确认"))
        self.assertIn("已经确认执行过", again)
        self.assertEqual(len(self.calls), 2)

    def test_batch_partial_failure_is_reported_not_faked(self):
        self.fail_names = {"赖福彬"}
        self._runner_send()
        reply = _runner(reply_bot.maybe_handle_pending_action(
            "cid-batch-dm", "邹京龙", "u-admin", "确认"))
        self.assertIn("私聊发送失败", reply)
        self.assertIn("成功 1 人", reply)
        self.assertIn("失败 1 人", reply)
        self.assertNotIn("已私聊发送成功", reply)
        self.assertIn("赖福彬", reply)
        self.assertEqual(len(self.calls), 2)

    def test_group_confirm_hides_batch_recipients_and_body(self):
        dm_entry.clear()
        ctx = {**self._ctx(), "chat_id": "cid-batch-group"}
        ask, _ = _runner(reply_bot._run_tool_impl(
            "send_dm", {"names": ["陈潘", "赖福彬"], "text": "今晚打球"}, ctx))
        self.assertIn("私聊发送一条消息（共 2 人）", ask)
        self.assertNotIn("陈潘", ask)
        self.assertNotIn("今晚打球", ask)
        rec = pending_action.load("cid-batch-group", "u-admin", "邹京龙")
        self.assertNotIn("陈潘", pending_action.describe(rec))

    def test_batch_dry_run_parks_nothing(self):
        ctx = self._ctx()
        out = _runner(reply_bot._tool_send_dm(
            {"names": ["陈潘", "赖福彬"], "text": "hi", "dry_run": 1}, ctx))
        self.assertIn("[DRY-RUN]", out)
        self.assertIn("共 2 人", out)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all("--dry-run" in c for c in self.calls))
        self.assertIsNone(pending_action.load("cid-batch-dm", "u-admin", "邹京龙"))

    def _runner_send(self):
        ctx = self._ctx()
        _runner(reply_bot._run_tool_impl(
            "send_dm", {"names": ["陈潘", "赖福彬"], "text": "今晚打球"}, ctx))


if __name__ == "__main__":
    unittest.main()
