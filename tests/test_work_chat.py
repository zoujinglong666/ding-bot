# -*- coding: utf-8 -*-
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import reply_bot
import work_chat_tools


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
                workdays_only=True, evening_only=True))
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


if __name__ == "__main__":
    unittest.main()
