# -*- coding: utf-8 -*-
"""回归：澄清选项贴题、自由文本可回答、卡片提示语不再形成澄清风暴。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402


class TestClarifyFlow(unittest.TestCase):
    def test_document_options_are_grounded(self) -> None:
        opts = reply_bot._clarify_options(
            "document_qa", ["web_search", "code_qa"], "找出车牌相关的文档")
        self.assertIn("在钉盘/云文档按关键词搜索", opts)
        self.assertNotIn("查前端组件用法", opts)

    def test_free_text_answer_from_quoted_message(self) -> None:
        content = ("[引用@智能小助手] 我不太确定你要问什么～\n"
                   "1. 联网搜索\n2. 查前端组件用法\n"
                   "（点上方卡片按钮，或回复数字都可以）\n"
                   "去云文档搜")
        answer = reply_bot._free_text_clarify_answer(content, ["联网搜索", "查前端组件用法"])
        self.assertEqual(answer, "去云文档搜")

    def test_card_boilerplate_is_not_an_answer(self) -> None:
        content = ("[引用@智能小助手] 你的意思更接近哪一个？\n"
                   "点选后我会继续处理～\n"
                   "（点上方卡片按钮，或回复数字都可以）")
        self.assertIsNone(
            reply_bot._free_text_clarify_answer(content, ["联网搜索", "查某人的档案"]))

    def test_combined_question_never_appends_boilerplate_twice(self) -> None:
        pend = {"original": "抓取北大官网回答三个问题"}
        self.assertEqual(
            reply_bot._combined_question(pend, "点选后我会继续处理～"),
            "抓取北大官网回答三个问题")
        once = reply_bot._combined_question(pend, "联网搜索")
        twice = reply_bot._combined_question({"original": once}, "联网搜索")
        self.assertEqual(once, twice)
        self.assertEqual(twice.count("我的意思是"), 1)

    def test_only_asker_can_answer_clarify(self) -> None:
        pend = {"asker_id": "open-asker-123", "asker_uid": "98765"}
        self.assertTrue(reply_bot._is_clarify_asker("open-asker-123", pend))
        self.assertTrue(reply_bot._is_clarify_asker("98765", pend))
        self.assertFalse(reply_bot._is_clarify_asker("open-other-999", pend))
        self.assertFalse(reply_bot._is_clarify_asker("55555", pend))
        self.assertFalse(reply_bot._is_clarify_asker("", pend))

    def test_pure_number_still_wins(self) -> None:
        content = "@智能小助手 2"
        self.assertEqual(
            reply_bot._clarify_reply_option(content, ["联网搜索", "查前端组件用法"]),
            "查前端组件用法")

    def test_same_asker_new_message_drops_old_pending(self) -> None:
        cid = "cid-clarify-storm-test"
        reply_bot.pending_clarifies[cid] = {
            "options": ["联网搜索", "查某人的档案"],
            "original": "旧问题",
            "asker_id": "asker-1",
            "expires": time.time() + 300,
        }
        card = AsyncMock()
        try:
            with patch.object(reply_bot, "send_clarify_card", card), \
                    patch.object(reply_bot, "send_reply", new_callable=AsyncMock):
                handled = asyncio.run(reply_bot.route_clarify_flow(
                    {"conversation_id": cid, "sender_open_dingtalk_id": "asker-1"},
                    "新问题", ["web_search", "person_profile"], "general"))
            self.assertFalse(handled)
            self.assertNotIn(cid, reply_bot.pending_clarifies)
            card.assert_not_awaited()
        finally:
            reply_bot.pending_clarifies.pop(cid, None)


if __name__ == "__main__":
    unittest.main()
