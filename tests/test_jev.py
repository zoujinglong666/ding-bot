# -*- coding: utf-8 -*-
"""回归：Jev 决策模型封装与意图路由接入（失败一律 fail-open）。"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core import jev  # noqa: E402


class TestJev(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_disabled_without_key(self) -> None:
        with patch.dict(os.environ, {"JEV_ENABLED": "auto",
                                     "OPENROUTER_API_KEY": "",
                                     "TYPESAFE_API_KEY": ""}):
            self.assertFalse(jev.enabled())
            self.assertIsNone(self.run_async(
                jev.jev_choice("state", "q", {"a": "A"})))

    def test_choice_parses_probabilities(self) -> None:
        ans = MagicMock()
        ans.choice = "tool"
        ans.confidence = 0.93
        ans.probabilities = {"tool": 0.93, "answer": 0.05, "clarify": 0.02}
        resp = MagicMock()
        resp.answers = {"route": ans}
        with patch.dict(os.environ, {"JEV_ENABLED": "1",
                                     "OPENROUTER_API_KEY": "sk-test"}), \
                patch.object(jev, "_system_one", new_callable=AsyncMock,
                             return_value=resp):
            out = self.run_async(jev.jev_choice(
                "state", "q", {"tool": "t", "answer": "a", "clarify": "c"}, "route"))
        self.assertEqual(out["choice"], "tool")
        self.assertAlmostEqual(out["confidence"], 0.93)
        self.assertAlmostEqual(out["probabilities"]["answer"], 0.05)

    def test_route_uses_jev_when_confident(self) -> None:
        with patch.object(reply_bot, "JEV_ROUTE_ENABLED", True), \
                patch.object(reply_bot, "JEV_ROUTE_MIN_CONF", 0.85), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "jev_choice", new_callable=AsyncMock,
                             return_value={"choice": "clarify", "confidence": 0.91,
                                           "probabilities": {}}), \
                patch.object(reply_bot, "_langchain_text",
                             new_callable=AsyncMock, return_value=None) as llm:
            out = self.run_async(reply_bot.route_intent("jev-c1", "这个是什么", "u1"))
        self.assertEqual(out, ("clarify", 0.91))
        llm.assert_not_awaited()

    def test_route_falls_back_when_low_conf(self) -> None:
        with patch.object(reply_bot, "JEV_ROUTE_ENABLED", True), \
                patch.object(reply_bot, "JEV_ROUTE_MIN_CONF", 0.85), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "jev_choice", new_callable=AsyncMock,
                             return_value={"choice": "answer", "confidence": 0.5,
                                           "probabilities": {}}), \
                patch.object(reply_bot, "_langchain_text", new_callable=AsyncMock,
                             return_value='{"choice":"tool","confidence":0.7}') as llm:
            out = self.run_async(reply_bot.route_intent("jev-c2", "查一下文档", "u2"))
        self.assertEqual(out, ("tool", 0.7))
        llm.assert_awaited_once()

    def test_402_cooldown_blocks_further_calls(self) -> None:
        jev.reset_cooldown()
        jev._cool(Exception("402 Insufficient credits"))
        self.assertTrue(jev.is_cooling())
        with patch.object(jev, "enabled", return_value=True), \
                patch.object(jev, "api_key", return_value="sk-test"), \
                patch.object(jev, "AsyncTypeSafeClient") as client_cls:
            out = self.run_async(jev.jev_noul("state", "q"))
        self.assertIsNone(out)
        client_cls.assert_not_called()
        jev.reset_cooldown()


if __name__ == "__main__":
    unittest.main()
