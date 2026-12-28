# -*- coding: utf-8 -*-
"""2026-12-08 修复：请假一次填完模板与代理人边界回归。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.flows import leave_flow  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402

NOW = datetime(2026, 12, 8, 14, 0, 0)

FILLED = """类型：调休
时间：2026-12-09 09:00 → 2026-12-09 18:30
事由：加班调休
职务代理人：邹京龙
入职日期：2025-09-18"""


class TestLeaveTemplate(unittest.TestCase):
    def test_short_request_asks_for_template(self) -> None:
        self.assertTrue(leave_flow.needs_leave_template("我要请假", now=NOW))
        self.assertTrue(leave_flow.needs_leave_template("给我一个请假模板", now=NOW))

    def test_partial_request_asks_for_template(self) -> None:
        self.assertTrue(leave_flow.needs_leave_template("明天请一天病假", now=NOW))

    def test_full_request_with_defaults_skips_template(self) -> None:
        defaults = {"agent": "邹京龙", "hire_date": "2025-09-18"}
        text = "明天请一天病假，职务代理人：邹京龙，入职日期2025-09-18"
        self.assertFalse(leave_flow.needs_leave_template(text, defaults, NOW))

    def test_confirm_does_not_trigger_template(self) -> None:
        self.assertFalse(leave_flow.needs_leave_template("确认提交请假", now=NOW))

    def test_view_leave_is_query_not_new_request(self) -> None:
        for text in ("查看我的请假", "查一下我的请假记录", "我的请假进度", "看看我的休假审批"):
            self.assertTrue(leave_flow.is_leave_query(text), text)
            self.assertFalse(leave_flow.is_leave_request(text), text)
            self.assertFalse(leave_flow.needs_leave_template(text, now=NOW), text)

    def test_new_leave_request_is_not_query(self) -> None:
        self.assertFalse(leave_flow.is_leave_query("我要请假"))
        self.assertTrue(leave_flow.is_leave_request("我要请假"))

    def test_template_contains_all_required_fields(self) -> None:
        text = leave_flow.build_leave_template({"agent": "邹京龙"}, NOW)
        for label in ("类型：", "时间：", "事由：", "职务代理人：", "入职日期："):
            self.assertIn(label, text)
        self.assertIn("不能是申请人本人", text)
        self.assertIn("2026-12-09", text)

    def test_parse_filled_template(self) -> None:
        form = leave_flow.parse_leave_form(FILLED, NOW)
        self.assertIsNotNone(form)
        assert form is not None
        self.assertEqual(form["leave_type"], "调休")
        self.assertEqual(form["start"], "2026-12-09 09:00")
        self.assertEqual(form["end"], "2026-12-09 18:30")
        self.assertEqual(form["reason"], "加班调休")
        self.assertEqual(form["agent"], "邹京龙")
        self.assertEqual(form["hire_date"], "2025-09-18")

    def test_ordinary_sentence_is_not_parsed_as_template(self) -> None:
        self.assertIsNone(leave_flow.parse_leave_form("明天请一天病假", NOW))

    def test_fast_args_include_all_template_fields(self) -> None:
        args = rb._leave_args_from_text(FILLED)
        self.assertEqual(args.get("leave_type"), "调休")
        self.assertEqual(args.get("reason"), "加班调休")
        self.assertEqual(args.get("agent"), "邹京龙")
        self.assertEqual(args.get("hire_date"), "2025-09-18")

    def test_only_model_leave_intent_enters_leave_flow(self) -> None:
        """tads/tab97342e：评价别人请假不是 leave_create，不得进入请假模板流程。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        ctx = SimpleNamespace(admin=True, is_dm=False, evt={},
                              question="今天陈潘故意请假不来开会，评价下这种行为")
        self.assertIsNone(asyncio.run(rb.maybe_handle_leave_intent(
            ctx, {"intent": "chitchat", "slots": {"casual_mode": "banter"}})))
        self.assertIsNone(asyncio.run(rb.maybe_handle_leave_intent(
            ctx, {"intent": "general", "slots": {}})))
        # 模型明确给出 leave_create 时才转私聊，群里不展示详情
        ctx_leave = SimpleNamespace(admin=True, is_dm=False,
                                    evt={"conversation_id": "cid-g"}, question="我要请假")
        with patch.object(rb, "_redirect_leave_to_dm", AsyncMock(return_value=True)):
            dec = asyncio.run(rb.maybe_handle_leave_intent(
                ctx_leave, {"intent": "leave_create", "slots": {}}))
        self.assertIsNotNone(dec)
        self.assertEqual(dec.action, rb.STOP)
        # 私聊里模型判 leave_create 仍回可复制模板（正常请假链路不受影响）
        dm = SimpleNamespace(admin=True, is_dm=True, chat_id="cid-dm-test",
                             sender="邹京龙", sender_id="u-leave-test",
                             question="我要请假", raw_text="我要请假", evt={})
        dec_dm = asyncio.run(rb.maybe_handle_leave_intent(
            dm, {"intent": "leave_create", "slots": {}}))
        self.assertIsNotNone(dec_dm)
        self.assertIn("请假模板", getattr(dec_dm, "answer", ""))


if __name__ == "__main__":
    unittest.main()
