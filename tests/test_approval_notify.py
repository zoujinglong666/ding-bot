# -*- coding: utf-8 -*-
"""审批主动通知 + 一句话审批单测（2026-12-15）"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.runtime import reply_bot


def _items():
    return [
        {"processInstanceId": "INST-A", "title": "请假申请",
         "originatorName": "叶智强"},
        {"processInstanceId": "INST-B", "title": "报销申请",
         "originatorName": "赖福彬"},
    ]


class ApprovalSnapshotTest(unittest.TestCase):
    def test_snapshot_and_diff(self):
        snap = reply_bot.approval_snapshot(_items())
        self.assertEqual(set(snap), {"INST-A", "INST-B"})
        self.assertIn("请假申请", snap["INST-A"])
        self.assertIn("叶智强", snap["INST-A"])
        # 首轮基线为空 → 两条都算新增；第二轮无新增
        self.assertEqual(len(reply_bot.approval_new_items({}, snap)), 2)
        self.assertEqual(reply_bot.approval_new_items(snap, snap), [])
        # 新到达一条 → 只报新的
        snap2 = dict(snap)
        snap2["INST-C"] = "加班申请（发起人 张三）"
        fresh = reply_bot.approval_new_items(snap, snap2)
        self.assertEqual(fresh, ["加班申请（发起人 张三）"])

    def test_malformed_items_ignored(self):
        snap = reply_bot.approval_snapshot([None, "x", {"id": ""}])
        self.assertEqual(snap, {})

    def test_notify_format_mentions_usage(self):
        out = reply_bot.format_approval_notify(["请假申请（发起人 叶智强）"])
        self.assertIn("同意审批", out)
        self.assertIn("拒绝审批", out)


class ApprovalCommandTest(unittest.TestCase):
    def _park_text(self):
        return "确认要同意审批【请假申请】吗？"

    @staticmethod
    def _fake_items(*_a, **_kw):
        async def _inner():
            return _items()
        return _inner

    def test_trigger_gates(self):
        async def _run(q):
            return await reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", q, True)
        # 命中
        with patch.object(reply_bot, "_approval_pending_items",
                          new=self._fake_items()), \
             patch.object(reply_bot, "_run_tool_impl",
                          new=unittest.mock.AsyncMock(
                              return_value=(self._park_text(), None))):
            asyncio.run(_run("同意审批"))
        # 不命中：无动作词 / 无「审批」词
        with patch.object(reply_bot, "_approval_pending_items",
                          new=self._fake_items()):
            self.assertEqual(asyncio.run(_run("帮我查一下审批进度到哪了")), "")
            self.assertEqual(asyncio.run(_run("同意这个方案")), "")

    def test_commentary_about_approval_is_not_command(self):
        """评论审批流程不能被「审批+同意」子串抢答成审批操作。"""
        out = asyncio.run(reply_bot.maybe_handle_approval_command(
            "c", "邹京龙", "u1",
            "我不同意请假审批流程这样定，评价下", True))
        self.assertEqual(out, "")

    def test_non_admin_rejected(self):
        out = asyncio.run(reply_bot.maybe_handle_approval_command(
            "c", "叶智强", "u2", "同意审批", False))
        self.assertIn("仅管理员", out)

    def test_no_pending(self):
        async def _empty():
            return []
        with patch.object(reply_bot, "_approval_pending_items", new=_empty):
            out = asyncio.run(reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", "同意审批", True))
        self.assertIn("没有", out)

    def test_multiple_pending_asks_index(self):
        with patch.object(reply_bot, "_approval_pending_items",
                          new=self._fake_items()):
            out = asyncio.run(reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", "同意审批", True))
        self.assertIn("2 条待处理审批", out)
        self.assertIn("1. 请假申请", out)

    def test_index_and_keyword_select(self):
        captured = {}

        async def fake_run(name, args, ctx, **kw):
            captured["args"] = args
            return self._park_text(), None

        with patch.object(reply_bot, "_approval_pending_items",
                          new=self._fake_items()), \
             patch.object(reply_bot, "_run_tool_impl", new=fake_run):
            asyncio.run(reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", "同意审批 2", True))
            self.assertEqual(captured["args"]["instance_id"], "INST-B")
            self.assertEqual(captured["args"]["action"], "approve")
            asyncio.run(reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", "拒绝 请假审批", True))
            self.assertEqual(captured["args"]["instance_id"], "INST-A")
            self.assertEqual(captured["args"]["action"], "reject")

    def test_keyword_miss_lists_pending(self):
        with patch.object(reply_bot, "_approval_pending_items",
                          new=self._fake_items()):
            out = asyncio.run(reply_bot.maybe_handle_approval_command(
                "c", "邹京龙", "u1", "同意 出差审批", True))
        self.assertIn("没有找到标题含「出差」", out)
        self.assertIn("1. 请假申请", out)


import unittest.mock  # noqa: E402  供 AsyncMock 使用

if __name__ == "__main__":
    unittest.main()
