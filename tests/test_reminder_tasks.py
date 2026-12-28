# -*- coding: utf-8 -*-
"""定时提醒任务注册表：取消/清空/生命周期/边界 单元测试（2026-12-15）"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.runtime import reply_bot as rb


def _flush_tasks(loop):
    loop.run_until_complete(asyncio.sleep(0.05))


class ReminderRegistryTest(unittest.TestCase):
    def setUp(self):
        rb.REMINDER_REGISTRY.clear()
        rb._REMINDER_SEQ = 0
        self._tmp = tempfile.mkdtemp()
        self._old_log = rb._REMINDER_OPS_LOG
        rb._REMINDER_OPS_LOG = os.path.join(self._tmp, "ops.jsonl")

    def tearDown(self):
        # 结束所有残留协程，避免 orphan task 警告
        for rec in rb.REMINDER_REGISTRY.values():
            t = rec.get("task")
            if t and not t.done():
                t.cancel()
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(asyncio.sleep(0.05))
        except Exception:
            pass
        loop.close()
        rb.REMINDER_REGISTRY.clear()
        rb._REMINDER_OPS_LOG = self._old_log

    def _spawn(self, sleep=30):
        return asyncio.get_event_loop().create_task(asyncio.sleep(sleep))

    def _run(self, coro):
        return asyncio.new_event_loop().run_until_complete(coro)

    def test_register_cancel_flow(self):
        loop = asyncio.new_event_loop()
        try:
            task = loop.create_task(asyncio.sleep(30))
            rec = rb.reminder_register("cid-1", "喝水", 1, 5, task)
            self.assertEqual(rec["status"], "running")
            self.assertTrue(rec["task_id"].startswith("R-"))
            msg = rb.reminder_cancel(rec["task_id"], "邹京龙")
            self.assertIn("已取消", msg)
            self.assertIn("剩余 5 次", msg)
            self.assertEqual(rec["status"], "cancelled")
            _flush_tasks(loop)
            self.assertTrue(task.cancelled() or task.done())
        finally:
            loop.close()
        with open(rb._REMINDER_OPS_LOG, encoding="utf-8") as f:
            ops = [json.loads(x) for x in f if x.strip()]
        self.assertEqual({o["op"] for o in ops}, {"create", "cancel"})
        self.assertEqual(ops[-1]["operator"], "邹京龙")

    def test_cancel_nonexistent_with_hint(self):
        msg = rb.reminder_cancel("R-9999", "x")
        self.assertIn("没有找到", msg)
        self.assertIn("没有进行中的定时任务", msg)

    def test_cancel_done_task_rejected(self):
        loop = asyncio.new_event_loop()
        try:
            task = loop.create_task(asyncio.sleep(0.01))
            rec = rb.reminder_register("c", "t", 1, 3, task)
            loop.run_until_complete(task)
            rb.reminder_finish(rec["task_id"])
            msg = rb.reminder_cancel(rec["task_id"], "x")
            self.assertIn("已经完成", msg)
            self.assertEqual(rec["status"], "done")
        finally:
            loop.close()

    def test_cancel_twice_idempotent(self):
        loop = asyncio.new_event_loop()
        try:
            task = loop.create_task(asyncio.sleep(30))
            rec = rb.reminder_register("c", "t", 1, 3, task)
            rb.reminder_cancel(rec["task_id"], "x")
            msg2 = rb.reminder_cancel(rec["task_id"], "x")
            self.assertIn("已是取消状态", msg2)
        finally:
            loop.close()

    def test_clear_all_and_empty(self):
        loop = asyncio.new_event_loop()
        try:
            tasks = [loop.create_task(asyncio.sleep(30)) for _ in range(3)]
            recs = [rb.reminder_register(f"c{i}", "t", 1, 5, t)
                    for i, t in enumerate(tasks)]
            msg = rb.reminder_clear("管理员")
            self.assertIn("已清空 3 条", msg)
            for r in recs:
                self.assertEqual(r["status"], "cancelled")
            _flush_tasks(loop)
            for t in tasks:
                self.assertTrue(t.cancelled() or t.done())
            msg2 = rb.reminder_clear("管理员")
            self.assertIn("无需清空", msg2)
        finally:
            loop.close()

    def test_clear_keeps_done_tasks_untouched(self):
        loop = asyncio.new_event_loop()
        try:
            t1 = loop.create_task(asyncio.sleep(0.01))
            r1 = rb.reminder_register("c", "old", 1, 2, t1)
            loop.run_until_complete(t1)
            rb.reminder_finish(r1["task_id"])
            t2 = loop.create_task(asyncio.sleep(30))
            r2 = rb.reminder_register("c", "new", 1, 2, t2)
            msg = rb.reminder_clear("x")
            self.assertIn("已清空 1 条", msg)
            self.assertEqual(r1["status"], "done")
            self.assertEqual(r2["status"], "cancelled")
        finally:
            loop.close()

    def test_listing_only_running(self):
        loop = asyncio.new_event_loop()
        try:
            t1 = loop.create_task(asyncio.sleep(30))
            r1 = rb.reminder_register("cid-abc12345", "开会提醒", 5, 4, t1)
            self.assertIn(r1["task_id"], rb.reminder_listing())
            rb.reminder_cancel(r1["task_id"], "x")
            self.assertIn("没有进行中", rb.reminder_listing())
        finally:
            loop.close()

    def test_run_reminder_lifecycle(self):
        """协程自然跑完 → done，sent 与发送次数一致。"""
        async def scenario():
            with patch.object(rb, "send_reply", new=AsyncMock(return_value=True)), \
                 patch.object(rb, "emit_trigger"), \
                 patch.object(rb, "spawn", side_effect=lambda c: asyncio.create_task(c)):
                rec = await rb._tool_set_reminder(
                    {"text": "喝水", "interval_minutes": 1, "times": 2},
                    {"sender_id": "u1", "sender": "邹京龙", "chat_id": "cid-x"})
                # 缩短真实等待：直接操作注册表里的协程无法改 sleep，
                # 改为手动验证 sent 回写路径
                return rec
        # interval 最小 1 分钟，端到端等待不现实；直接测 _run_reminder 小间隔
        async def scenario2():
            with patch.object(rb, "send_reply", new=AsyncMock(return_value=True)), \
                 patch.object(rb, "emit_trigger"):
                task = asyncio.create_task(
                    rb._run_reminder("cid-y", "测试", 0, 2, "R-9001"))
                # interval=0 → 立即连发；register 不在此路径里，手动登记
                rb.REMINDER_REGISTRY["R-9001"] = {
                    "task_id": "R-9001", "chat_id": "cid-y", "text": "测试",
                    "interval": 0, "times": 2, "sent": 0, "status": "running",
                    "task": task, "created_at": "", "finished_at": ""}
                await task
                self.assertEqual(rb.REMINDER_REGISTRY["R-9001"]["status"], "done")
                self.assertEqual(rb.REMINDER_REGISTRY["R-9001"]["sent"], 2)
        self._run(scenario2())

    def test_cancelled_not_overwritten_to_done(self):
        """取消后协程 finally 不许把状态改回 done（状态一致性核心）。"""
        async def scenario():
            task = asyncio.create_task(
                rb._run_reminder("cid-z", "x", 5, 3, "R-9002"))
            rb.REMINDER_REGISTRY["R-9002"] = {
                "task_id": "R-9002", "chat_id": "cid-z", "text": "x",
                "interval": 5, "times": 3, "sent": 0, "status": "running",
                "task": task, "created_at": "", "finished_at": ""}
            await asyncio.sleep(0.02)
            rb.reminder_cancel("R-9002", "op")
            with patch.object(rb, "send_reply", new=AsyncMock(return_value=True)), \
                 patch.object(rb, "emit_trigger"):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                self.assertEqual(rb.REMINDER_REGISTRY["R-9002"]["status"],
                                 "cancelled")
        self._run(scenario())


class ReminderCommandTest(unittest.TestCase):
    def setUp(self):
        rb.REMINDER_REGISTRY.clear()
        rb._REMINDER_SEQ = 0

    def tearDown(self):
        for rec in rb.REMINDER_REGISTRY.values():
            t = rec.get("task")
            if t and not t.done():
                t.cancel()
        rb.REMINDER_REGISTRY.clear()

    def test_non_admin_rejected(self):
        out = self._run(rb.maybe_handle_reminder_command(
            "c", "叶智强", "u2", "清空定时任务", False))
        self.assertIn("仅管理员", out)
        # 非管理员无任务号的泛「取消提醒」不拦截（避免误伤聊天）
        out2 = self._run(rb.maybe_handle_reminder_command(
            "c", "叶智强", "u2", "帮我取消提醒一下下午三点", False))
        self.assertEqual(out2, "")

    def _run(self, coro):
        return asyncio.new_event_loop().run_until_complete(coro)

    def test_admin_cancel_with_id(self):
        async def s():
            task = asyncio.create_task(asyncio.sleep(30))
            rec = rb.reminder_register("c", "t", 1, 3, task)
            out = await rb.maybe_handle_reminder_command(
                "c", "邹京龙", "u1", f"取消定时任务 {rec['task_id']}", True)
            self.assertIn("已取消", out)
        self._run(s())

    def test_admin_cancel_without_id_lists(self):
        out = self._run(rb.maybe_handle_reminder_command(
            "c", "邹京龙", "u1", "取消定时任务", True))
        self.assertIn("没有进行中的定时任务", out)

    def test_admin_clear_parks_via_gateway(self):
        async def s():
            with patch.object(rb, "_run_tool_impl",
                              new=AsyncMock(return_value=("确认要清空吗？", None))):
                out = await rb.maybe_handle_reminder_command(
                    "c", "邹京龙", "u1", "清空定时任务", True)
                self.assertIn("确认", out)
        self._run(s())

    def test_loose_cancel_word_not_intercepted(self):
        """「取消提醒」之外的说法（如取消会议）不进本路径。"""
        for text in ("取消明天的会议安排", "怎么取消定时提醒", "清空提醒会怎样",
                     "帮我取消提醒一下下午三点"):
            out = self._run(rb.maybe_handle_reminder_command(
                "c", "邹京龙", "u1", text, True))
            self.assertEqual(out, "", text)


if __name__ == "__main__":
    unittest.main()
