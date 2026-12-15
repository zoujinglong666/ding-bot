# -*- coding: utf-8 -*-
"""打卡固定命令：只回可点击的打卡入口，不做任何考勤写操作。

用户要求：「我说打卡 你就弹出链接，我一点击就可以到打卡界面」。
这里守两件事：
1) 只有纯指令（打卡/帮我打卡/上班打卡…）才命中，提问和否定句不能被抢答；
2) 回复只有一条消息，且同时带钉钉深链与 https 兜底链接。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import reply_bot  # noqa: E402
from agent_core.content_semantics import analyze_content  # noqa: E402


class ClockCommandDetectionTest(unittest.TestCase):
    def test_command_variants(self) -> None:
        for text in ("打卡", "打个卡", "帮我打卡", "我要打卡",
                     "上班打卡", "下班打卡", "打卡！", "打卡。"):
            self.assertEqual(analyze_content(text).command,
                             "attendance:clock", text)

    def test_question_or_negation_is_not_command(self) -> None:
        for text in ("今天打卡了吗", "打卡率怎么统计", "打卡记录在哪看",
                     "打卡有什么用", "别打卡", "不想打卡"):
            self.assertEqual(analyze_content(text).command, "", text)

    def test_other_commands_unaffected(self) -> None:
        self.assertEqual(analyze_content("合并 develop 到 uat").command,
                         "gitlab:mr:develop:uat")
        self.assertEqual(analyze_content("帮我打个包发测试环境").command, "build")


class ClockHandlerTest(unittest.TestCase):
    def _run(self, question: str):
        sent: list[str] = []

        async def fake_send(chat_id: str, text: str) -> bool:
            sent.append(text)
            return True

        async def go() -> bool:
            sem = analyze_content(question)
            with patch.object(reply_bot, "send_reply", fake_send), \
                    patch.object(reply_bot, "record_history"):
                return await reply_bot.maybe_handle_clock_command(
                    "cid", "测试用户", "u1", question, sem)

        return asyncio.run(go()), sent

    def test_sends_single_message_with_both_links(self) -> None:
        handled, sent = self._run("打卡")
        self.assertTrue(handled)
        self.assertEqual(len(sent), 1)
        text = sent[0]
        self.assertIn(reply_bot.ATTENDANCE_DEEPLINK, text)
        self.assertIn(reply_bot.ATTENDANCE_PAGE_URL, text)
        # 深链必须指向考勤页，不能是别的 dingtalkclient 页面
        self.assertIn("dingtalkclient/page/link", reply_bot.ATTENDANCE_DEEPLINK)
        self.assertIn("attend.dingtalk.com", reply_bot.ATTENDANCE_PAGE_URL)

    def test_non_command_does_not_send(self) -> None:
        handled, sent = self._run("今天谁发言最多")
        self.assertFalse(handled)
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
