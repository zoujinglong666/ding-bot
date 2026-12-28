# -*- coding: utf-8 -*-
"""受限计算沙箱的汉字笔画辅助函数与截断工具 JSON 回归。"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import chinese_strokes, code_sandbox  # noqa: E402


class ChineseStrokesTest(unittest.TestCase):
    def test_known_stroke_counts_and_non_hanzi_none(self) -> None:
        self.assertEqual(chinese_strokes.chinese_strokes("\u9648\u798f"), [7, 13])
        self.assertEqual(chinese_strokes.chinese_strokes("\u738b"), [4])
        vals = chinese_strokes.chinese_strokes("Aaron\uff08\u674e\uff09")
        self.assertIsNone(vals[0])
        self.assertEqual(vals[-2], 7)
        self.assertIsNone(vals[-1])

    def test_sandbox_exposes_helper_and_allows_unicodedata(self) -> None:
        out = code_sandbox.run(
            'import unicodedata\n'
            'names = data["names"]\n'
            'best = []\n'
            'for n in names:\n'
            '    ss = [x for x in chinese_strokes(n) if x]\n'
            '    if len(ss) >= 2:\n'
            '        best.append((sum(ss), len(ss), n))\n'
            'print(max(best), min(best))\n'
            'print(unicodedata.name(chr(0x9648)))',
            data={"names": ["\u738b\u4e8c", "Aaron\uff08\u9648\u798f\uff09", "\u674e\u4e00"]},
        )
        self.assertIn("(20, 2, 'Aaron\uff08\u9648\u798f\uff09')", out)
        self.assertIn("(6, 2, '\u738b\u4e8c')", out)
        self.assertIn("CJK UNIFIED IDEOGRAPH-9648", out)

    def test_truncated_tool_json_is_not_executed_as_empty_args(self) -> None:
        from app.runtime import reply_bot

        truncated = '[TOOL] run_calculation {"code": "print(1'
        texts = [truncated, "\u8fd9\u6b21\u6ca1\u6709\u6cd5\u7b97\u51fa\u7ed3\u679c\u3002"]
        tool = AsyncMock()
        with patch.object(reply_bot, "_planner_needed", lambda q: False), \
                patch.object(reply_bot, "_plan_from_intent", lambda d, a: None), \
                patch.object(reply_bot, "fallback_plan_for_intent", lambda d: None), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "_model_answer_failed", return_value=""), \
                patch.object(reply_bot, "_langchain_text", AsyncMock(side_effect=texts)), \
                patch.object(reply_bot, "run_tool_structured", tool):
            answer, _used = asyncio.run(reply_bot.answer_with_tools(
                "cid-truncated-json", "\u5f20\u4e09", "\u7b97\u4e00\u4e0b 1+1",
                deadline=time.monotonic() + 60))
        tool.assert_not_awaited()
        self.assertIn("\u6ca1\u6709\u6cd5\u7b97\u51fa", answer)


if __name__ == "__main__":
    unittest.main()
