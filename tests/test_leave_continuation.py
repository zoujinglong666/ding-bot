# -*- coding: utf-8 -*-
"""回归：请假草稿续跑的门槛。

为什么单独锁这个门槛：草稿续跑是绕过意图模型的快路径，误判代价很高——
管理员说一句「明天天气怎么样」如果被当成请假续跑，就会莫名其妙进入请假流程。
这里只验证「该接管的接管、不该接管的交回正常管线」。
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.flows import leave_flow  # noqa: E402
from app.runtime import reply_bot  # noqa: E402

CTX = {"chat_id": "cid-9", "sender": "赖福彬", "sender_id": "u-9"}


class TestLeaveContinuation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="leave_cont_")
        self._old = leave_flow._DEFAULTS_FILE
        leave_flow._DEFAULTS_FILE = os.path.join(self.tmp, "defaults.json")
        leave_flow._DEFAULTS = None
        leave_flow._DRAFTS.clear()
        from app.tools import media_registry
        media_registry.clear()
        self.calls: list[dict] = []

        async def fake_run(args, ctx):
            self.calls.append(dict(args))
            return "FAST"

        self._patch = mock.patch.object(reply_bot, "_leave_fast_run", fake_run)
        self._patch.start()
        self.key = leave_flow.draft_key("cid-9", "u-9", "赖福彬")

    def tearDown(self) -> None:
        self._patch.stop()
        leave_flow._DEFAULTS_FILE = self._old
        leave_flow._DEFAULTS = None
        leave_flow._DRAFTS.clear()
        from app.tools import media_registry
        media_registry.clear()

    def _ask(self, text: str):
        return asyncio.run(reply_bot.maybe_continue_leave(
            CTX["chat_id"], CTX["sender"], CTX["sender_id"], text))

    def test_no_draft_passes_through(self) -> None:
        self.assertIsNone(self._ask("明天"))

    def test_incomplete_draft_accepts_date(self) -> None:
        leave_flow.save_draft(self.key, {"leave_type": "病假"})
        self.assertEqual(self._ask("明天"), "FAST")
        self.assertEqual(len(self.calls), 1)
        self.assertIn("start", self.calls[0])

    def test_unrelated_chatter_not_hijacked(self) -> None:
        leave_flow.save_draft(self.key, {"leave_type": "病假"})
        for text in ("明天天气怎么样", "今天谁请假了", "帮我查一下审批"):
            self.assertIsNone(self._ask(text), text)

    def test_confirm_uses_draft_start(self) -> None:
        leave_flow.save_draft(self.key, {
            "leave_type": "病假", "start": "2026-12-09 09:00",
            "req_json": {"processCode": "P"}})
        self.assertEqual(self._ask("确认提交请假"), "FAST")
        self.assertEqual(self.calls[0]["confirm"], 1)
        self.assertEqual(self.calls[0]["start"], "2026-12-09 09:00")

    def test_cancel_clears_draft(self) -> None:
        leave_flow.save_draft(self.key, {"leave_type": "病假"})
        msg = self._ask("算了吧")
        self.assertIn("不提交", msg or "")
        self.assertFalse(leave_flow.load_draft(self.key))
        self.assertEqual(self.calls, [])

    def test_plan_edit_accepted_but_chatter_ignored(self) -> None:
        leave_flow.save_draft(self.key, {
            "leave_type": "病假", "start": "2026-12-09 09:00",
            "req_json": {"processCode": "P"}})
        # 已经有方案时，代理人/入职日期都已问过，不应再被当成补字段
        leave_flow.remember_user_default("u-9", hire_date="2020-03-01", agent="王五")
        self.assertEqual(self._ask("改成后天下午"), "FAST")
        self.assertEqual(self._ask("改成全天"), "FAST")
        self.assertIsNone(self._ask("这个审批人是谁"))

    def test_supplement_defaults_continue_without_model(self) -> None:
        # 首次请假：缺入职日期与代理人，工具会问「还差：…」
        leave_flow.save_draft(self.key, {"leave_type": "病假",
                                         "start": "2026-12-09 09:00"})
        self.assertEqual(self._ask("入职日期2020-03-01，代理人陈潘"), "FAST")
        self.assertEqual(self.calls[0]["hire_date"], "2020-03-01")
        self.assertEqual(self.calls[0]["agent"], "陈潘")

    def test_bare_name_fills_agent_only_when_waiting(self) -> None:
        leave_flow.save_draft(self.key, {"leave_type": "病假",
                                         "start": "2026-12-09 09:00"})
        self.assertEqual(self._ask("陈潘"), "FAST")
        self.assertEqual(self.calls[0]["agent"], "陈潘")

    def test_photo_only_attaches_to_plan(self) -> None:
        from app.tools import media_registry
        img = os.path.join(self.tmp, "sick.jpg")
        with open(img, "wb") as fh:
            fh.write(b"\xff\xd8\xff" + b"0" * 64)
        media_registry.register(CTX["chat_id"], img, CTX["sender_id"], CTX["sender"])
        leave_flow.save_draft(self.key, {
            "leave_type": "病假", "start": "2026-12-09 09:00",
            "req_json": {"processCode": "P"}})
        self.assertEqual(
            asyncio.run(reply_bot.maybe_attach_leave_photo(
                CTX["chat_id"], CTX["sender"], CTX["sender_id"])), "FAST")
        # 已并入图片后再次只发图，不再重复跑（避免来回刷同一份方案）
        leave_flow.save_draft(self.key, {
            "leave_type": "病假", "images": [img],
            "req_json": {"processCode": "P"}})
        self.assertIsNone(asyncio.run(reply_bot.maybe_attach_leave_photo(
            CTX["chat_id"], CTX["sender"], CTX["sender_id"])))
        media_registry.clear()


if __name__ == "__main__":
    unittest.main()
