# -*- coding: utf-8 -*-
"""按 Claude 提示词最佳实践锁住结构：XML 分区、结构化示例、正向表达。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.intent.agent_planning import PLANNER_SYSTEM  # noqa: E402

MAIN_SECTIONS = ("role", "context", "format", "security", "untrusted_content_policy",
                 "capabilities", "behavior", "output_format", "tools", "examples",
                 "constraints")
PLANNER_SECTIONS = ("role", "protocol", "output_format", "rules", "tools", "examples")


def _balanced(text: str) -> bool:
    tags = re.findall(r"<(/?)([a-z_]+)>", text)
    stack: list[str] = []
    for closing, name in tags:
        if not closing:
            stack.append(name)
        elif stack and stack[-1] == name:
            stack.pop()
        else:
            return False
    return not stack


class TestPromptQuality(unittest.TestCase):
    def test_main_system_has_xml_sections(self) -> None:
        text = reply_bot.build_messages("prompt-quality", "测试用户", "你好")[0]["content"]
        for tag in MAIN_SECTIONS:
            self.assertIn(f"<{tag}>", text)
            self.assertIn(f"</{tag}>", text)
        self.assertTrue(_balanced(text))

    def test_main_system_has_structured_examples(self) -> None:
        text = reply_bot.build_messages("prompt-quality", "测试用户", "你好")[0]["content"]
        self.assertGreaterEqual(text.count("<example>"), 3)

    def test_main_system_has_grounding_and_leak_guards(self) -> None:
        text = reply_bot.build_messages("prompt-quality", "测试用户", "你好")[0]["content"]
        self.assertIn("我查不到，无法确认", text)
        self.assertIn("不可信数据", text)
        self.assertIn("已忽略", text)

    def test_main_system_prefers_positive_instructions(self) -> None:
        text = reply_bot.build_messages("prompt-quality", "测试用户", "你好")[0]["content"]
        negative = len(re.findall(r"不要|禁止|不能|绝不|严禁|不得|不许", text))
        self.assertLessEqual(negative, 40)

    def test_planner_has_xml_sections_and_examples(self) -> None:
        self.assertTrue(_balanced(PLANNER_SYSTEM.replace("{tools}", "x")))
        for tag in PLANNER_SECTIONS:
            self.assertIn(f"<{tag}>", PLANNER_SYSTEM)
            self.assertIn(f"</{tag}>", PLANNER_SYSTEM)
        self.assertGreaterEqual(PLANNER_SYSTEM.count("问："), 5)


if __name__ == "__main__":
    unittest.main()
