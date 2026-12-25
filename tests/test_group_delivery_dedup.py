# -*- coding: utf-8 -*-
"""群聊「发到群里」单出口回归：当前回答已含图片/结果时不再二次群发或要求确认。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import pending_action  # noqa: E402
from app.runtime import dm_entry, reply_bot  # noqa: E402


class GroupDeliveryDedupTest(unittest.TestCase):
    def setUp(self) -> None:
        pending_action.clear_all()
        dm_entry.clear()
        reply_bot._WRITE_SEEN.clear()

    def tearDown(self) -> None:
        pending_action.clear_all()
        dm_entry.clear()
        reply_bot._WRITE_SEEN.clear()

    def test_group_send_merges_into_reply_without_confirm(self) -> None:
        ctx = {"chat_id": "cid-group-dedup", "sender": "邹京龙",
               "sender_id": "u-admin", "question": "把图片发到群里"}
        with patch.object(reply_bot, "is_admin", return_value=True):
            text, struct = asyncio.run(reply_bot._run_tool_impl(
                "send_group_message",
                {"markdown": "![组织架构图](https://example.com/a.png)"},
                ctx))
        self.assertIsNotNone(struct)
        self.assertEqual(ctx.get("_auto_reply_answer"),
                         "![组织架构图](https://example.com/a.png)")
        self.assertIsNone(pending_action.load("cid-group-dedup", "u-admin", "邹京龙"))
        self.assertNotIn("确认要", text)

    def test_mention_all_and_file_still_require_confirm(self) -> None:
        ctx = {"chat_id": "cid-group-confirm", "sender": "邹京龙",
               "sender_id": "u-admin", "question": "艾特全群/发文件"}
        with patch.object(reply_bot, "is_admin", return_value=True):
            ask, struct = asyncio.run(reply_bot._run_tool_impl(
                "send_group_message", {"mention_all": 1, "text": "新年快乐"}, dict(ctx)))
        self.assertIsNone(struct)
        self.assertIn("确认要", ask)
        self.assertIsNotNone(pending_action.load("cid-group-confirm", "u-admin", "邹京龙"))

        pending_action.clear_all()
        with patch.object(reply_bot, "is_admin", return_value=True):
            ask2, struct2 = asyncio.run(reply_bot._run_tool_impl(
                "send_group_message", {"file": "report.pdf"}, dict(ctx)))
        self.assertIsNone(struct2)
        self.assertIn("确认要", ask2)

    def test_react_returns_picture_content_directly_no_confirmation(self) -> None:
        marker = '[TOOL] send_group_message {"markdown":"![组织架构图](https://example.com/a.png)"}'
        with patch.object(reply_bot, "_planner_needed", lambda _q: False), \
                patch.object(reply_bot, "_plan_from_intent", lambda _d, _a: None), \
                patch.object(reply_bot, "fallback_plan_for_intent", lambda _d: None), \
                patch.object(reply_bot, "is_admin", return_value=True), \
                patch.object(reply_bot, "_langchain_text", AsyncMock(return_value=marker)):
            answer, used = asyncio.run(reply_bot.answer_with_tools(
                "cid-group-react", "邹京龙", "把图片发到群里",
                sender_id="u-admin"))
        self.assertTrue(used)
        self.assertIn("![组织架构图](https://example.com/a.png)", answer)
        self.assertNotIn("确认要", answer)
        self.assertIsNone(pending_action.load("cid-group-react", "u-admin", "邹京龙"))

    def test_multi_task_does_not_duplicate_already_returned_image(self) -> None:
        prior = "**1/2 生成图片**\n![组织架构图](https://example.com/a.png)"
        later = "## 组织架构图\n![组织架构图](https://example.com/a.png)\n负责人：Julia"
        self.assertEqual(
            reply_bot._dedupe_multi_task_delivery(later, prior),
            "（图片已包含在上方回答中，并已随本条消息发送到本群）")
        other = "![另一张图](https://example.com/b.png)"
        self.assertEqual(reply_bot._dedupe_multi_task_delivery(other, prior), other)

    def test_prompt_delivery_is_not_separate_subtask(self) -> None:
        from app.intent import agent_intent, agent_planning

        self.assertIn("不是独立子任务", agent_intent.INTENT_SYSTEM_PROMPT)
        self.assertIn("本轮最终回答会自动发送到当前群", agent_intent.INTENT_SYSTEM_PROMPT)
        self.assertIn("不需要 send_group_message", agent_planning.PLANNER_SYSTEM)
        msgs = reply_bot.build_messages("cid", "测试", "把图片发到群里")
        self.assertIn("不要调用它", msgs[0]["content"])


if __name__ == "__main__":
    unittest.main()
