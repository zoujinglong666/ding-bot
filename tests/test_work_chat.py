# -*- coding: utf-8 -*-
import asyncio
import json
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from app.runtime import reply_bot
from app.tools import work_chat_tools


def _dws_payload():
    return {
        "complete": True,
        "data": {
            "messages": [
                {"messageId": "m1", "senderName": "张三", "conversationTitle": "项目群",
                 "createdAt": "2026-12-01 19:00:00", "text": "项目排期今晚同步"},
                {"messageId": "m2", "senderName": "张三", "conversationTitle": "项目群",
                 "createdAt": "2026-12-01 19:02:00", "text": "今晚吃什么"},
                {"messageId": "m1", "senderName": "张三", "conversationTitle": "项目群",
                 "createdAt": "2026-12-01 19:00:00", "text": "项目排期今晚同步"},
            ]
        },
    }


class WorkChatTest(unittest.TestCase):
    def test_fetch_dedup_and_format(self):
        with patch.object(work_chat_tools, "run_dws_json",
                          AsyncMock(return_value=_dws_payload())) as run:
            rows, complete = asyncio.run(work_chat_tools.fetch_work_messages(
                "张三", "2026-12-01 18:30:00", "2026-12-01 23:59:59",
                workdays_only=True))
        self.assertTrue(complete)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].message_id, "m1")
        command = run.await_args.args[0]
        self.assertIn("--start", command)
        self.assertIn("2026-12-01T18:30:00+08:00", command)
        self.assertIn("--end", command)
        self.assertIn("2026-12-01T23:59:59+08:00", command)

    def test_range_over_limit_rejected(self):
        with self.assertRaises(ValueError):
            asyncio.run(work_chat_tools.fetch_work_messages(
                "张三", "2026-01-01 00:00:00", "2026-12-01 00:00:00"))

    def test_only_work_records_are_output(self):
        rows = [
            work_chat_tools.WorkMessage(1, "m1", "2026-12-01 19:00:00", "张三",
                                        "项目群", "项目排期今晚同步"),
            work_chat_tools.WorkMessage(2, "m2", "2026-12-01 19:02:00", "张三",
                                        "项目群", "今晚吃什么"),
        ]
        reply = {
            "results": [
                {"index": 1, "is_work": True, "category": "项目",
                 "reason": "排期沟通", "confidence": 0.95},
                {"index": 2, "is_work": False, "category": "其他",
                 "reason": "私人闲聊", "confidence": 0.9},
            ]
        }
        resp = MagicMock()
        resp.choices = [MagicMock(message=MagicMock(content=json.dumps(reply)))]
        with patch.object(reply_bot.ai_client.chat.completions, "create",
                          AsyncMock(return_value=resp)):
            judged, errors = asyncio.run(work_chat_tools.judge_work_messages(rows))
        text = work_chat_tools.format_work_records(judged, "张三", errors, True)
        self.assertIn("项目排期今晚同步", text)
        self.assertNotIn("今晚吃什么", text)
        self.assertEqual(errors, [])

    def test_admin_gate(self):
        slots = {"person": "张三", "start": "2026-12-01 18:30:00",
                 "end": "2026-12-01 23:59:00"}
        with patch.object(reply_bot, "is_admin", lambda s, i: False):
            out = asyncio.run(reply_bot.maybe_answer_work_chat(
                "c", "张三", "导出工作聊天", None, "u", slots))
        self.assertIn("仅管理员", out)

    def test_admin_handler_calls_collector(self):
        slots = {"person": "张三", "start": "2026-12-01 18:30:00",
                 "end": "2026-12-01 23:59:00"}
        with patch.object(reply_bot, "is_admin", lambda s, i: True), \
                patch.object(reply_bot, "collect_work_chat",
                             AsyncMock(return_value="OK")) as collect:
            out = asyncio.run(reply_bot.maybe_answer_work_chat(
                "c", "张三", "导出工作聊天", None, "u", slots))
        self.assertEqual(out, "OK")
        collect.assert_awaited_once()

    def test_dispatch_passes_slots_to_work_handler(self):
        slots = {"person": "张三", "start": "2026-12-01 18:30:00",
                 "end": "2026-12-01 23:59:00"}
        with patch.object(reply_bot, "is_admin", lambda s, i: True), \
                patch.object(reply_bot, "collect_work_chat",
                             AsyncMock(return_value="OK")) as collect:
            tag, out = asyncio.run(reply_bot.dispatch_intent(
                {"intent": "work_chat_export", "slots": slots},
                "c", "张三", "导出工作聊天", "u"))
        self.assertEqual(tag, "WORK-CHAT")
        self.assertEqual(out, "OK")
        collect.assert_awaited_once()

    def test_only_evening_messages_kept(self):
        """工作记录只导出 18:30 之后的消息：白天（哪怕明确给了整天范围）一律不计入。"""
        msgs = [
            {"messageId": "d1", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-12-01 10:00:00", "text": "上午的需求评审纪要我已经发群里了"},
            {"messageId": "e1", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-12-01 20:15:00", "text": "晚上的排期调整已经同步给测试"},
        ]

        def fake_judge(rows):
            marked = [work_chat_tools.WorkMessage(
                index=m.index, message_id=m.message_id, ts=m.ts, sender=m.sender,
                conversation=m.conversation, text=m.text, prev=m.prev,
                is_work=True, category="项目", reason="工作", confidence=0.9)
                for m in rows]
            return marked, []

        with patch.object(work_chat_tools, "run_dws_json",
                          AsyncMock(return_value=self._payload(msgs))), \
                patch.object(work_chat_tools, "_conversation_names",
                             AsyncMock(return_value={})), \
                patch.object(work_chat_tools, "judge_work_messages",
                             AsyncMock(side_effect=fake_judge)) as judge:
            out = asyncio.run(work_chat_tools.collect_work_chat(
                "张三", "2026-12-01 00:00:00", "2026-12-01 23:59:59"))
        self.assertIn("晚上的排期调整", out)
        self.assertNotIn("上午的需求评审", out)
        self.assertIn("共 1 条", out)
        judged_rows = judge.await_args.args[0]
        self.assertEqual([m.message_id for m in judged_rows], ["e1"])

    def test_evening_cutoff_boundary(self):
        """边界：18:29 不算，18:30 起算。"""
        rows = [
            work_chat_tools.WorkMessage(1, "b1", "2026-12-01 18:29:59", "张三",
                                        "项目群", "差一分钟"),
            work_chat_tools.WorkMessage(2, "b2", "2026-12-01 18:30:00", "张三",
                                        "项目群", "刚好到点"),
        ]
        with patch.object(work_chat_tools, "_conversation_names",
                          AsyncMock(return_value={})):
            kept, _complete = asyncio.run(work_chat_tools._postprocess(
                rows, True, "张三", datetime(2026, 12, 1, 0, 0),
                datetime(2026, 12, 1, 23, 59)))
        self.assertEqual([m.message_id for m in kept], ["b2"])

    # ==================== 近半年循环分段（2026-12-15 新增） ====================

    def test_segment_count(self):
        # 半年 = 183 天 → 6 个 31 天窗口
        self.assertEqual(work_chat_tools.segment_count(
            "2026-06-15 00:00:00", "2026-12-14 23:59:59"), 6)
        self.assertEqual(work_chat_tools.segment_count(
            "2026-12-01 00:00:00", "2026-12-20 00:00:00"), 1)
        with self.assertRaises(ValueError):
            work_chat_tools.segment_count(
                "2025-06-01 00:00:00", "2026-12-14 00:00:00")

    @staticmethod
    def _payload(msgs):
        return {"complete": True, "data": {"messages": msgs}}

    def test_collect_multi_window_dedup(self):
        """两段窗口共享同一条 messageId 时只保留一条；单段失败不中断整体。"""
        window_a = [
            {"messageId": "a1", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-06-20 20:00:00", "text": "需求评审通过"},
            {"messageId": "shared", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-07-01 21:00:00", "text": "边界消息"},
        ]
        window_b = [
            {"messageId": "shared", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-07-01 21:00:00", "text": "边界消息"},
            {"messageId": "b1", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-07-20 19:30:00", "text": "提测完成"},
        ]

        async def fake_run_dws_json(cmd, timeout=60):
            start = cmd[cmd.index("--start") + 1]
            if start.startswith("2026-06-15"):
                return self._payload(window_a)
            return self._payload(window_b)

        def fake_judge(rows):
            marked = [work_chat_tools.WorkMessage(
                index=m.index, message_id=m.message_id, ts=m.ts, sender=m.sender,
                conversation=m.conversation, text=m.text, prev=m.prev,
                is_work=True, category="项目", reason="工作", confidence=0.9)
                for m in rows]
            return marked, []

        with patch.object(work_chat_tools, "run_dws_json",
                          AsyncMock(side_effect=fake_run_dws_json)), \
                patch.object(work_chat_tools, "_conversation_names",
                             AsyncMock(return_value={})), \
                patch.object(work_chat_tools, "judge_work_messages",
                             AsyncMock(side_effect=fake_judge)):
            out = asyncio.run(work_chat_tools.collect_work_chat(
                "张三", "2026-06-15 00:00:00", "2026-08-14 00:00:00"))
        # 两窗原始 4 条（a1+shared, shared+b1），shared 跨窗去重后共 3 条唯一消息
        self.assertIn("共 3 条", out)
        self.assertIn("需求评审通过", out)
        self.assertIn("提测完成", out)
        self.assertEqual(out.count("边界消息"), 1)

    def test_collect_segment_failure_not_reported_as_empty(self):
        """一段拉取失败时不得输出「没有聊天记录」，需注明失败段并保留其余段。"""
        window_b = [
            {"messageId": "b1", "senderName": "张三", "conversationTitle": "项目群",
             "createdAt": "2026-07-20 19:30:00", "text": "提测完成"},
        ]

        async def fake_run_dws_json(cmd, timeout=60):
            start = cmd[cmd.index("--start") + 1]
            if start.startswith("2026-06-15"):
                raise RuntimeError("接口超时")
            return self._payload(window_b)

        def fake_judge(rows):
            marked = [work_chat_tools.WorkMessage(
                index=m.index, message_id=m.message_id, ts=m.ts, sender=m.sender,
                conversation=m.conversation, text=m.text, prev=m.prev,
                is_work=True, category="项目", reason="工作", confidence=0.9)
                for m in rows]
            return marked, []

        with patch.object(work_chat_tools, "run_dws_json",
                          AsyncMock(side_effect=fake_run_dws_json)), \
                patch.object(work_chat_tools, "_conversation_names",
                             AsyncMock(return_value={})), \
                patch.object(work_chat_tools, "judge_work_messages",
                             AsyncMock(side_effect=fake_judge)):
            out = asyncio.run(work_chat_tools.collect_work_chat(
                "张三", "2026-06-15 00:00:00", "2026-08-14 00:00:00"))
        self.assertIn("提测完成", out)
        self.assertIn("拉取失败", out)
        self.assertNotIn("没有聊天记录", out)

    def test_handler_long_range_goes_background(self):
        """>31 天请求转后台导出：立即返回 ack，完成后推送结果并清理状态。"""
        slots = {"person": "张三", "start": "2026-06-15 18:30:00",
                 "end": "2026-12-14 23:59:00"}

        async def drive():
            out = await reply_bot.maybe_answer_work_chat(
                "c", "张三", "导出近半年工作聊天", None, "u", slots)
            for _ in range(50):
                if "c" not in reply_bot._WORKCHAT_RUNNING:
                    break
                await asyncio.sleep(0.01)
            return out

        with patch.object(reply_bot, "is_admin", lambda s, i: True), \
                patch.object(reply_bot, "collect_work_chat",
                             AsyncMock(return_value="半年的记录")) as collect, \
                patch.object(reply_bot, "send_reply",
                             AsyncMock(return_value=True)) as send:
            out = asyncio.run(drive())
        self.assertIn("后台", out)
        self.assertIn("6 个窗口", out)
        collect.assert_awaited_once()
        send.assert_awaited_once()
        pushed = send.await_args.args[1]
        self.assertIn("半年的记录", pushed)
        self.assertNotIn("c", reply_bot._WORKCHAT_RUNNING)

    def test_handler_rejects_over_half_year(self):
        """超 183 天直接拒绝，不进入后台任务。"""
        slots = {"person": "张三", "start": "2025-06-15 18:30:00",
                 "end": "2026-12-14 23:59:00"}
        with patch.object(reply_bot, "is_admin", lambda s, i: True), \
                patch.object(reply_bot, "collect_work_chat",
                             AsyncMock(return_value="OK")) as collect:
            out = asyncio.run(reply_bot.maybe_answer_work_chat(
                "c", "张三", "导出一年半", None, "u", slots))
        self.assertIn("最多查询", out)
        collect.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
