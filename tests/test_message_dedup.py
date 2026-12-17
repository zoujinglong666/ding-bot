# -*- coding: utf-8 -*-
"""消息级去重测试：事件流与历史补偿必须共用 messageId 去重。"""
import unittest
from collections import deque

from app.runtime import reply_bot


class MessageDedupTest(unittest.TestCase):
    def setUp(self):
        reply_bot._processed_message_ids.clear()

    def test_message_id_only_first_time(self):
        self.assertTrue(reply_bot.mark_message_seen("msg-1"))
        self.assertFalse(reply_bot.mark_message_seen("msg-1"))
        self.assertTrue(reply_bot.mark_message_seen("msg-2"))

    def test_empty_message_id_is_ignored(self):
        self.assertFalse(reply_bot.mark_message_seen(""))

    def test_build_messages_keeps_history_as_user_data(self):
        key = ("dedup-test-chat", "测试用户")
        hist = reply_bot.histories.setdefault(key, deque(maxlen=10))
        hist.clear()
        hist.append(("旧问题", "旧答案（机器人命名）"))
        try:
            messages = reply_bot.build_messages(key[0], key[1], "李四最近做了什么")
        finally:
            reply_bot.histories[key].clear()
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("历史对话", messages[-1]["content"])
        self.assertIn("李四最近做了什么", messages[-1]["content"])
        self.assertNotIn("（历史回答，仅供参考，非事实来源）", messages[-1]["content"])


if __name__ == "__main__":
    unittest.main()
