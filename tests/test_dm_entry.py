# -*- coding: utf-8 -*-
"""回归：管理员私聊入口（自聊会话）与群里请假静默转私聊。

保护三件事：
1. 只有管理员本人的自聊会话 + `/` 前缀才执行，别的单聊一律静默；
2. 群里请假不再返回假期类型/时间/事由/代理人，整单转到私聊；
3. 私聊回复走登录身份发送，绝不回落到群 webhook。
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
from app.runtime import message_delivery  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402

DM_CID = "cid-self-chat-test"
GROUP_CID = "cid-group-test"
OWNER = "owner-oid-1"


def _event(text: str, message_id: str = "") -> dict:
    return {
        "type": "user_im_message_receive_o2o_all",
        "conversation_id": DM_CID,
        "sender": "邹京龙",
        "sender_open_dingtalk_id": OWNER,
        "content": text,
        "message_id": message_id,
    }


class TestDmEntryParsing(unittest.TestCase):
    def setUp(self) -> None:
        dm_entry.clear()

    def test_only_slash_prefixed_text_is_a_command(self) -> None:
        self.assertEqual(dm_entry.strip_command("  /请假一天"), "请假一天")
        self.assertEqual(dm_entry.strip_command("／病假"), "病假")
        self.assertIsNone(dm_entry.strip_command("请假一天"))
        self.assertIsNone(dm_entry.strip_command("看聊天记录里的 / 符号"))

    def test_registry_limits_executable_conversations(self) -> None:
        self.assertFalse(dm_entry.is_direct(DM_CID))
        dm_entry.register(DM_CID, OWNER)
        self.assertTrue(dm_entry.is_direct(DM_CID))
        self.assertEqual(dm_entry.open_id_for(DM_CID), OWNER)
        self.assertFalse(dm_entry.is_direct(GROUP_CID))
        self.assertFalse(dm_entry.is_admin_sender("member-1", {OWNER}))
        self.assertTrue(dm_entry.is_admin_sender(OWNER, {OWNER}))

    def test_reply_goes_to_dm_not_group_webhook(self) -> None:
        dm_entry.register(DM_CID, OWNER)
        with patch.object(message_delivery, "run_dws",
                          AsyncMock(return_value='{"ok": true}')) as mock_dws, \
             patch.object(message_delivery, "_active_webhook",
                          side_effect=AssertionError("私聊不能走群 webhook")):
            ok = asyncio.run(message_delivery.send_reply(DM_CID, "请假方案"))
        self.assertTrue(ok)
        args = mock_dws.await_args.args[0]
        self.assertIn("--as", args)
        self.assertIn("user", args)
        self.assertIn(OWNER, args)
        # 长文本改走 --body-stdin（命令行参数会被 32K 上限/换行切割破坏），
        # 正文经 stdin_text 传入，不再拼进 argv；私聊同样走 markdown，
        # 这样 [文字](链接) 能渲染成可点文字而不是露出 URL。
        self.assertIn("--body-stdin", args)
        self.assertIn("--markdown", args)
        self.assertEqual(mock_dws.await_args.kwargs.get("stdin_text"), "请假方案")


class TestDirectStreamRouting(unittest.TestCase):
    def setUp(self) -> None:
        dm_entry.clear()
        dm_entry.register(DM_CID, OWNER)
        self.old_admins = list(rb.ADMIN_IDS)
        rb.ADMIN_IDS[:] = [OWNER]

    def tearDown(self) -> None:
        rb.ADMIN_IDS[:] = self.old_admins
        dm_entry.clear()

    def _capture(self) -> list:
        queue = asyncio.Queue()
        with patch.object(rb, "mark_message_seen", return_value=True), \
             patch.object(rb, "mark_content_seen", return_value=True):
            rb._handle_direct_stream_event(_event("/病假", "msg-1"), queue)
        items = []
        while not queue.empty():
            items.append(queue.get_nowait())
        return items

    def test_owner_slash_command_is_enqueued(self) -> None:
        items = self._capture()
        self.assertEqual(len(items), 1)
        evt, question = items[0]
        self.assertEqual(question, "病假")
        self.assertTrue(evt["_dm"])
        self.assertEqual(evt["conversation_id"], DM_CID)

    def test_other_peer_and_plain_text_are_silent(self) -> None:
        dm_entry.clear()
        self.assertEqual(self._capture(), [])  # 会话未登记（同事单聊/未解析）
        dm_entry.register(DM_CID, OWNER)
        evt = _event("今天天气不错", "msg-2")
        queue = asyncio.Queue()
        rb._handle_direct_stream_event(evt, queue)
        self.assertTrue(queue.empty())
        other = _event("/请假", "msg-3")
        other["sender_open_dingtalk_id"] = "someone-else"
        rb._handle_direct_stream_event(other, queue)
        self.assertTrue(queue.empty())

    def test_self_check_phrases_are_recognized(self) -> None:
        for text in ("ping", "self-chat", "self chat",
                     "小助手你在吗", "在吗"):
            self.assertTrue(rb.is_dm_self_check(text), text)
        self.assertFalse(rb.is_dm_self_check("查一下文档"))
        self.assertFalse(rb.is_dm_self_check("ping 一下张三"))

    def test_photo_supplement_needs_a_draft(self) -> None:
        from app.flows import leave_flow
        leave_flow._DRAFTS.clear()
        evt = _event("[图片](mediaId=xyz)", "msg-4")
        queue = asyncio.Queue()
        rb._handle_direct_stream_event(evt, queue)
        self.assertTrue(queue.empty())
        key = leave_flow.draft_key(DM_CID, OWNER, "邹京龙")
        leave_flow.save_draft(key, {"leave_type": "病假"})
        rb._handle_direct_stream_event(evt, queue)
        self.assertFalse(queue.empty())
        item = queue.get_nowait()
        self.assertTrue(item[0]["_media_only"])
        leave_flow._DRAFTS.clear()


class TestGroupLeaveSilence(unittest.TestCase):
    def test_submit_leave_is_denied_outside_dm(self) -> None:
        old_admins = list(rb.ADMIN_IDS)
        rb.ADMIN_IDS[:] = [OWNER]
        dm_entry.clear()
        dm_entry.register(DM_CID, OWNER)
        try:
            with patch.object(dm_entry, "entry_enabled", return_value=True):
                denied = rb.tool_denied(
                    "submit_leave", {}, {"chat_id": GROUP_CID, "sender_id": OWNER})
                allowed = rb.tool_denied(
                    "submit_leave", {}, {"chat_id": DM_CID, "sender_id": OWNER})
        finally:
            rb.ADMIN_IDS[:] = old_admins
            dm_entry.clear()
        self.assertIn("私聊", denied)
        self.assertEqual(allowed, "")

    def test_group_leave_is_redirected_without_group_reply(self) -> None:
        old_queue = rb.event_queue
        queue = asyncio.Queue()
        rb.event_queue = queue
        try:
            with patch.object(rb, "ensure_self_chat_id", AsyncMock(return_value=DM_CID)), \
                 patch.object(rb, "send_reply",
                              side_effect=AssertionError("群里不能回任何请假内容")):
                ok = asyncio.run(rb._redirect_leave_to_dm(
                    {"conversation_id": GROUP_CID, "sender": "邹京龙",
                     "sender_open_dingtalk_id": OWNER, "content": "明天请一天病假"},
                    "明天请一天病假"))
            self.assertTrue(ok)
            self.assertEqual(queue.qsize(), 1)
            evt, question = queue.get_nowait()
            self.assertEqual(evt["conversation_id"], DM_CID)
            self.assertEqual(question, "明天请一天病假")
        finally:
            rb.event_queue = old_queue


if __name__ == "__main__":
    unittest.main()
