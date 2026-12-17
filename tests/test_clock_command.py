# -*- coding: utf-8 -*-
"""打卡固定命令：只回可点击的打卡入口，不做任何考勤写操作。

用户要求：「我说打卡 你就弹出链接，我一点击就可以到打卡界面」，
群聊也要支持，且不要把 URL 明文展示出来。

这里守四件事：
1) 只有纯指令（打卡/帮我打卡/上班打卡…）才命中，提问和否定句不能被抢答；
2) 群聊不 @ 机器人也能触发（固定命令），普通发言不会被惊动；
3) 回复只有一条消息，链接以文字形式展示，明文 URL 不出现；
4) 群聊 markdown / 私聊 markdown 都能渲染 [文字](链接)。
"""
from __future__ import annotations

import asyncio
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.content_semantics import (  # noqa: E402
    analyze_content, fixed_group_command,
)
from app.agent_core.gateway.inbound import InboundGateway  # noqa: E402

_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")


def _visible_text(text: str) -> str:
    """去掉 markdown 链接目标，只留用户能看到的文字。"""
    return _LINK_TARGET_RE.sub("]", text)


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


class ClockGroupTriggerTest(unittest.TestCase):
    """群聊固定命令：不 @ 也能触发，但只限整句纯指令。"""

    def _gateway(self) -> InboundGateway:
        return InboundGateway(
            ["cid-1"], "智能小助手",
            lambda a, b: a == b,
            lambda event_id: True,
            lambda q, evt: q,
            lambda content: (content.split("@智能小助手", 1)[1].strip()
                             if "@智能小助手" in content else None),
            lambda text: text,
            lambda evt: False,
            fixed_command=fixed_group_command)

    def test_bare_clock_triggers_without_mention(self) -> None:
        ok, question = self._gateway().fast_path_ok(
            {"event_id": "1", "sender": "张三", "content": "打卡"})
        self.assertTrue(ok)
        self.assertEqual(question, "打卡")

    def test_mentioned_clock_still_triggers(self) -> None:
        ok, question = self._gateway().fast_path_ok(
            {"event_id": "2", "sender": "张三", "content": "@智能小助手 打卡"})
        self.assertTrue(ok)
        self.assertEqual(question, "打卡")

    def test_ordinary_chat_is_not_triggered(self) -> None:
        for text in ("大家好", "今天打卡了吗", "打卡率怎么统计", "别打卡"):
            ok, _ = self._gateway().fast_path_ok(
                {"event_id": text, "sender": "张三", "content": text})
            self.assertFalse(ok, text)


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

    def test_url_is_hidden_behind_link_text(self) -> None:
        _, sent = self._run("打卡")
        visible = _visible_text(sent[0])
        # 用户可见文字里不能出现明文 URL / scheme（只在链接目标里）
        self.assertNotIn("http", visible)
        self.assertNotIn("dingtalk://", visible)
        self.assertIn("打开钉钉打卡", visible)

    def test_non_command_does_not_send(self) -> None:
        handled, sent = self._run("今天谁发言最多")
        self.assertFalse(handled)
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
