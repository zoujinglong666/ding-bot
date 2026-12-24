# -*- coding: utf-8 -*-
"""跨用户确认提示修复验证（I6 后续）：他人确认必须说清发起人，不误导"""
import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.runtime import reply_bot
import app.agent_core.pending_action as pending_action


class CrossUserConfirmTest(unittest.TestCase):
    def setUp(self):
        pending_action.clear_all()

    def tearDown(self):
        pending_action.clear_all()

    def test_other_user_confirm_names_initiator(self):
        """邹京龙挂起，赖福彬确认 → 提示发起人，不说「没有待确认」"""
        rec = pending_action.park(
            "chatA", "邹京龙", "uid_zjl", "send_group_message",
            {"mention_all": 1, "text": "新年快乐"}, "艾特全群")
        self.assertEqual(rec["status"], "parked")
        out = asyncio.run(reply_bot.maybe_handle_pending_action(
            "chatA", "赖福彬", "uid_lfb", "确认"))
        self.assertIn("邹京龙 发起", out)
        self.assertNotIn("没有待确认", out)
        # 挂起项不被他人确认消耗，发起人本人仍可确认
        rec2 = pending_action.load("chatA", "uid_zjl", "邹京龙")
        self.assertEqual(rec2.get("status"), "pending")

    def test_no_pending_still_says_none(self):
        out = asyncio.run(reply_bot.maybe_handle_pending_action(
            "chatB", "张三", "uid_zs", "确认"))
        self.assertIn("没有待确认", out)

    def test_confirm_question_mentions_owner_only(self):
        rec = pending_action.park(
            "chatC", "邹京龙", "uid_zjl", "send_group_message",
            {"mention_all": 1, "text": "hi"}, "q")
        self.assertIn("仅发起人本人确认生效", rec["question"])


if __name__ == "__main__":
    unittest.main()
