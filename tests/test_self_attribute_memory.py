# -*- coding: utf-8 -*-
"""回归：self_attribute 档案查不到软字段时回退本群记忆，且隔离他人 scope。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402

PROFILE = "姓名：邹京龙\n部门：前端组\n职位：前端工程师\n"


class TestSelfAttributeMemory(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def _call(self):
        return reply_bot.maybe_answer_self_attribute(
            "cid", "Carter（邹京龙）", "我有什么回答偏好？", None, "oid",
            {"attribute": "回答偏好"})

    def test_falls_back_to_memory_when_profile_lacks_field(self) -> None:
        layers = {"atoms": [{"kind": "Preference", "topic": "回答偏好",
                             "content": "偏好简洁回答", "scope": "本群"}]}
        with patch.object(reply_bot, "_tool_user_detail", return_value=PROFILE), \
                patch.object(reply_bot, "is_admin", return_value=True), \
                patch.object(reply_bot.get_memory_router(), "recall_layers",
                             return_value=layers):
            out = self.run_async(self._call())
        self.assertIn("偏好简洁回答", out)
        self.assertIn("来自本群记忆", out)

    def test_other_persons_memory_is_not_leaked(self) -> None:
        layers = {"atoms": [{"kind": "Preference", "topic": "回答偏好",
                             "content": "偏好长篇详细报告", "scope": "张三"}]}
        with patch.object(reply_bot, "_tool_user_detail", return_value=PROFILE), \
                patch.object(reply_bot, "is_admin", return_value=True), \
                patch.object(reply_bot.get_memory_router(), "recall_layers",
                             return_value=layers):
            out = self.run_async(self._call())
        self.assertIn("没有维护", out)
        self.assertNotIn("长篇详细报告", out)

    def test_no_memory_keeps_original_answer(self) -> None:
        with patch.object(reply_bot, "_tool_user_detail", return_value=PROFILE), \
                patch.object(reply_bot, "is_admin", return_value=True), \
                patch.object(reply_bot.get_memory_router(), "recall_layers",
                             return_value={"atoms": []}):
            out = self.run_async(self._call())
        self.assertIn("没有维护", out)


if __name__ == "__main__":
    unittest.main()
