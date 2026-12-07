# -*- coding: utf-8 -*-
"""回归：定时推送文案只能使用系统注入的真实时刻，模型不得自行编造。"""
from __future__ import annotations

import asyncio
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import push_bot  # noqa: E402


class TestPushTime(unittest.TestCase):
    def test_generate_injects_real_clock_time(self) -> None:
        completion = MagicMock()
        completion.choices = [MagicMock(message=MagicMock(content="醒神时刻！"))]
        create = AsyncMock(return_value=completion)

        before = datetime.now()
        with patch.object(push_bot.ai_client.chat.completions, "create", new=create):
            out = asyncio.run(push_bot.generate("生成一段60字内的温馨提醒"))
        after = datetime.now()

        self.assertEqual(out, "醒神时刻！")
        messages = create.await_args.kwargs["messages"]
        self.assertIn("禁止自行推算", messages[0]["content"])
        user = messages[1]["content"]
        weekday = "一二三四五六日"[before.weekday()]
        self.assertIn(f"{before:%Y-%m-%d}（星期{weekday}）", user)
        matched = re.search(r"当前时刻 (\d{2}:\d{2})", user)
        self.assertIsNotNone(matched)
        injected = matched.group(1)
        self.assertGreaterEqual(injected, before.strftime("%H:%M"))
        self.assertLessEqual(injected, after.strftime("%H:%M"))


if __name__ == "__main__":
    unittest.main()
