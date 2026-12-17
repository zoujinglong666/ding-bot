# -*- coding: utf-8 -*-
"""回归：机器人自身消息不得触发主动接话，避免同一问题回答两次。"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402


class TestProactiveSelfFilter(unittest.TestCase):
    def test_robot_aliases_detected(self) -> None:
        self.assertTrue(reply_bot._is_bot_sender(reply_bot.ROBOT_NAME))
        for alias in reply_bot.ROBOT_NAME_ALIASES:
            if str(alias).strip():
                self.assertTrue(reply_bot._is_bot_sender(alias))
        self.assertFalse(reply_bot._is_bot_sender("普通群成员"))

    def test_configured_other_bot_detected(self) -> None:
        with patch.dict(os.environ, {"BOT_SENDER_SKIP": "别的机器人"}):
            self.assertTrue(reply_bot._is_bot_sender("别的机器人"))

    def test_self_message_does_not_enter_relevance(self) -> None:
        evt = {
            "conversation_id": "cid-self-filter-test",
            "sender": reply_bot.ROBOT_NAME,
            "content": "主人，很抱歉，我尝试检索了北京大学新闻网，但无法准确给出第10篇文章的总结",
        }
        with patch.object(reply_bot, "GROUP_IDS", ["cid-self-filter-test"]), \
                patch.object(reply_bot.relevance_mod, "judge",
                             new_callable=AsyncMock) as judge:
            asyncio.run(reply_bot._check_relevance_and_trigger(evt))
        judge.assert_not_called()


if __name__ == "__main__":
    unittest.main()
