# -*- coding: utf-8 -*-
"""回归：模型内部工具调用标记不得泄漏到群聊。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime.message_delivery import sanitize_outbound  # noqa: E402


class TestMessageSanitizer(unittest.TestCase):
    def test_tool_call_block_removed(self) -> None:
        raw = ("我查一下今天群里的全量消息，重新统计一下 👇\n\n"
               "<tool_call>\n<function=chat_search>\n({})\n</function>\n</tool_call>")
        self.assertEqual(sanitize_outbound(raw), "我查一下今天群里的全量消息，重新统计一下 👇")

    def test_legacy_tool_tail_removed(self) -> None:
        raw = '查到了，结果是 A。[TOOL] search_chat {"query":"A"}'
        self.assertEqual(sanitize_outbound(raw), "查到了，结果是 A。")

    def test_prompt_leak_truncated(self) -> None:
        raw = ("张三在前端组。\n<constraints>使用自己的工具完成任务；"
               "只输出工具结果里出现过的链接。</constraints>")
        self.assertEqual(sanitize_outbound(raw), "张三在前端组。")

    def test_prompt_leak_only_uses_fallback(self) -> None:
        raw = "<role>你是钉钉群里的 AI 助手</role>"
        self.assertEqual(sanitize_outbound(raw), "（回复生成异常，请重新提问）")

    def test_normal_text_unchanged(self) -> None:
        raw = "今天发言最多的是邹京龙（7 条）。"
        self.assertEqual(sanitize_outbound(raw), raw)


if __name__ == "__main__":
    unittest.main()
