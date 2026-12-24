# -*- coding: utf-8 -*-
"""2026-12-24 黄金：冗余工具收敛（同一能力只保留一个模型可见工具，契约唯一）。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402


class TestRemindersConsolidation(unittest.TestCase):
    def test_single_reminders_tool(self) -> None:
        self.assertIn("reminders", reply_bot.TOOL_REGISTRY)
        self.assertNotIn("cancel_reminder", reply_bot.TOOL_REGISTRY)
        self.assertNotIn("clear_reminders", reply_bot.TOOL_REGISTRY)
        spec = reply_bot.TOOL_REGISTRY["reminders"]
        self.assertEqual(spec["confirm_when"], {"action": "clear"})
        self.assertFalse(spec["requires_confirmation"])

    def test_confirm_when_only_for_clear(self) -> None:
        self.assertTrue(reply_bot._confirm_when_triggered("reminders", {"action": "clear"}))
        self.assertFalse(reply_bot._confirm_when_triggered("reminders", {"action": "list"}))
        self.assertFalse(reply_bot._confirm_when_triggered("reminders", {"task_id": "R-1"}))

    def test_clear_parks_for_confirmation(self) -> None:
        from app.runtime import reply_bot as rb
        with patch.object(rb, "is_admin", return_value=True), \
                patch("app.agent_core.pending_action.park",
                      return_value={"status": "parked", "question": "确认清空？"}) as park:
            text, structured = asyncio.run(rb._run_tool_impl(
                "reminders", {"action": "clear"},
                {"chat_id": "c1", "sender": "管理员", "sender_id": "u1",
                 "question": "清空所有提醒"}))
        self.assertTrue(park.called)
        self.assertEqual(text, "确认清空？")
        self.assertIsNone(structured)

    def test_list_and_cancel_execute_without_confirm(self) -> None:
        from app.runtime import reply_bot as rb
        with patch.object(rb, "is_admin", return_value=True), \
                patch.object(rb, "reminder_running", return_value=[]), \
                patch.object(rb, "reminder_cancel", return_value="已取消 R-1"):
            list_text, _ = asyncio.run(rb._run_tool_impl(
                "reminders", {}, {"chat_id": "c1", "sender": "管理员", "sender_id": "u1",
                                  "question": "查看提醒"}))
            cancel_text, _ = asyncio.run(rb._run_tool_impl(
                "reminders", {"task_id": "R-1"},
                {"chat_id": "c1", "sender": "管理员", "sender_id": "u1",
                 "question": "取消提醒 R-1"}))
        self.assertIn("当前没有进行中的定时任务", list_text)
        self.assertIn("已取消 R-1", cancel_text)


class TestReadDocConsolidation(unittest.TestCase):
    def test_single_read_tool_handles_doc_and_sheet(self) -> None:
        rb = reply_bot
        self.assertNotIn("read_sheet", rb.TOOL_REGISTRY)
        spec = rb.TOOL_REGISTRY["read_doc"]
        self.assertIn("range", spec["params"])

        async def doc_fail(args, ctx):
            return "文档读取失败：不是文档"

        async def sheet_ok(args, ctx):
            return "表格数据：A1 | B1"

        with patch.object(rb, "_tool_read_doc", doc_fail), \
                patch.object(rb, "_tool_read_sheet", sheet_ok):
            text = asyncio.run(rb._tool_read_doc_any({"node": "n1"}, {}))
        self.assertIn("表格数据", text)

        async def doc_ok(args, ctx):
            return "文档内容（markdown）：正文"

        with patch.object(rb, "_tool_read_doc", doc_ok), \
                patch.object(rb, "_tool_read_sheet", sheet_ok):
            text = asyncio.run(rb._tool_read_doc_any({"node": "n1"}, {}))
            sheet = asyncio.run(rb._tool_read_doc_any({"node": "n1", "range": "A1:B2"}, {}))
        self.assertIn("文档内容", text)
        self.assertIn("表格数据", sheet)


class TestMinutesConsolidation(unittest.TestCase):
    def test_single_minutes_tool(self) -> None:
        rb = reply_bot
        self.assertIn("minutes", rb.TOOL_REGISTRY)
        self.assertNotIn("search_minutes", rb.TOOL_REGISTRY)
        self.assertNotIn("read_minutes", rb.TOOL_REGISTRY)

    def test_dispatch_by_id(self) -> None:
        rb = reply_bot
        calls: list = []

        async def fake_search(args, ctx):
            calls.append(("search", args))
            return "列表"

        async def fake_read(args, ctx):
            calls.append(("read", args))
            return "摘要"

        with patch.object(rb, "_tool_search_minutes", fake_search), \
                patch.object(rb, "_tool_read_minutes", fake_read):
            a = asyncio.run(rb._tool_minutes({"query": "评审", "days": 7}, {}))
            b = asyncio.run(rb._tool_minutes({"id": "m-1"}, {}))
        self.assertEqual((a, b), ("列表", "摘要"))
        self.assertEqual(calls[0][0], "search")
        self.assertEqual(calls[1], ("read", {"id": "m-1"}))


class TestGroupMessageConsolidation(unittest.TestCase):
    def test_single_group_write_tool(self) -> None:
        rb = reply_bot
        self.assertIn("send_group_message", rb.TOOL_REGISTRY)
        self.assertNotIn("mention_all", rb.TOOL_REGISTRY)
        spec = rb.TOOL_REGISTRY["send_group_message"]
        self.assertIn("mention_all", spec["params"])
        self.assertTrue(spec["requires_confirmation"])

    def test_mention_all_flag_routes_to_at_all(self) -> None:
        rb = reply_bot
        seen: list = []

        async def fake_at(args, ctx):
            seen.append(("at", args))
            return "已艾特"

        async def fake_send(args, ctx):
            seen.append(("send", args))
            return "已发送"

        with patch.object(rb, "_tool_mention_all", fake_at), \
                patch.object(rb, "_tool_send_group_message", fake_send):
            at = asyncio.run(rb._tool_send_group_message_any(
                {"mention_all": 1, "text": "新年快乐"}, {}))
            send = asyncio.run(rb._tool_send_group_message_any(
                {"text": "普通消息"}, {}))
        self.assertEqual((at, send), ("已艾特", "已发送"))
        self.assertEqual(seen[0], ("at", {"message": "新年快乐"}))
        self.assertEqual(seen[1][0], "send")


class TestSearchChatConsolidation(unittest.TestCase):
    def test_single_chat_read_tool(self) -> None:
        rb = reply_bot
        self.assertIn("search_chat", rb.TOOL_REGISTRY)
        self.assertNotIn("read_message_thread", rb.TOOL_REGISTRY)
        self.assertIn("message_id", rb.TOOL_REGISTRY["search_chat"]["params"])

    def test_message_id_routes_to_thread(self) -> None:
        rb = reply_bot
        seen: list = []

        async def fake_thread(args, ctx):
            seen.append(("thread", args))
            return "单条消息"

        async def fake_search(args, ctx):
            seen.append(("search", args))
            return "检索结果"

        with patch.object(rb, "_tool_read_message_thread", fake_thread), \
                patch.object(rb, "_tool_search_chat", fake_search):
            a = asyncio.run(rb._tool_search_chat_any({"message_id": "m1", "limit": 5}, {}))
            b = asyncio.run(rb._tool_search_chat_any({"keyword": "发言"}, {}))
        self.assertEqual((a, b), ("单条消息", "检索结果"))
        self.assertEqual(seen[0], ("thread", {"message_id": "m1", "limit": 5}))
        self.assertEqual(seen[1], ("search", {"keyword": "发言"}))


class TestContactsConsolidation(unittest.TestCase):
    def test_single_contacts_tool(self) -> None:
        rb = reply_bot
        self.assertIn("contacts", rb.TOOL_REGISTRY)
        for old in ("search_contact", "user_detail", "list_group_members"):
            self.assertNotIn(old, rb.TOOL_REGISTRY)
        params = rb.TOOL_REGISTRY["contacts"]["params"]
        for key in ("scope", "name", "dept", "role", "gender", "user_id", "limit"):
            self.assertIn(key, params)
        self.assertFalse(rb.TOOL_REGISTRY["contacts"]["requires_confirmation"])

    def test_scope_dispatch(self) -> None:
        rb = reply_bot
        seen: list = []

        async def fake_search(args, ctx):
            seen.append(("search", args))
            return "查人结果"

        async def fake_detail(args, ctx):
            seen.append(("profile", args))
            return "档案结果"

        async def fake_group(args, ctx):
            seen.append(("group", args))
            return "群成员结果"

        with patch.object(rb, "_tool_search_contact", fake_search), \
                patch.object(rb, "_tool_user_detail", fake_detail), \
                patch.object(rb, "_tool_list_group_members", fake_group):
            self.assertEqual(asyncio.run(rb._tool_contacts({"scope": "group"}, {})), "群成员结果")
            self.assertEqual(asyncio.run(rb._tool_contacts(
                {"scope": "profile", "name": "张三"}, {})), "档案结果")
            self.assertEqual(asyncio.run(rb._tool_contacts({}, {})), "档案结果")  # 无参=本人
            self.assertEqual(asyncio.run(rb._tool_contacts(
                {"scope": "search", "role": "产品经理"}, {})), "查人结果")
            self.assertEqual(asyncio.run(rb._tool_contacts({"name": "张三"}, {})), "查人结果")
        self.assertEqual([s[0] for s in seen], ["group", "profile", "profile", "search", "search"])

    def test_non_admin_profile_only_self(self) -> None:
        rb = reply_bot
        with patch.object(rb, "is_admin", return_value=False), \
                patch.object(rb, "_self_names", return_value={"张三"}):
            self.assertIn("只能查询自己的档案", rb.tool_denied(
                "contacts", {"scope": "profile", "name": "李四"},
                {"sender": "张三", "sender_id": "u1"}))
            self.assertEqual(rb.tool_denied(
                "contacts", {"scope": "search", "name": "李四"},
                {"sender": "张三", "sender_id": "u1"}), "")
            self.assertEqual(rb.tool_denied(
                "contacts", {},
                {"sender": "张三", "sender_id": "u1"}), "")


if __name__ == "__main__":
    unittest.main()
