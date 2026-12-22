# -*- coding: utf-8 -*-
"""P0/P1 结构性修复回归：缓存隔离、按群冷却、统一前置与权限提示。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from unittest.mock import AsyncMock, patch

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.preprocess import (  # noqa: E402
    normalize_slots, permission_denied, strip_mentions)


class TestP0(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def setUp(self) -> None:
        reply_bot.histories.clear()
        reply_bot.CACHE._data.clear()
        reply_bot._DECISION_MEMO.clear()
        reply_bot._model_block_until = 0.0
        reply_bot._model_block_by_chat.clear()

    def test_route_cache_key_includes_context(self) -> None:
        fake = '{"intent":"general","confidence":0.9,"slots":{}}'
        with patch.object(reply_bot, "_langchain_text", new_callable=AsyncMock,
                          return_value=fake) as llm:
            self.run_async(reply_bot.classify_intent_llm(
                "同样的问法", "u", "u", context=""))
            self.run_async(reply_bot.classify_intent_llm(
                "同样的问法", "u", "u", context="之前聊过别的"))
            self.run_async(reply_bot.classify_intent_llm(
                "同样的问法", "u", "u", context="", is_admin_user=True))
        self.assertEqual(llm.await_count, 3)
        # 同样的上下文/权限命中缓存，不重复调用模型
        with patch.object(reply_bot, "_langchain_text", new_callable=AsyncMock,
                          return_value=fake) as cached:
            self.run_async(reply_bot.classify_intent_llm(
                "同样的问法", "u", "u", context=""))
        self.assertEqual(cached.await_count, 0)

    def test_decision_memo_isolated_by_chat(self) -> None:
        with patch.object(reply_bot, "DECISION_ROUTER", True), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "_lexical_shortlist",
                             return_value=["search_contact"]), \
                patch.object(reply_bot, "_tool_choice_llm", new_callable=AsyncMock,
                             return_value=({"search_contact": 0.9}, True)):
            self.run_async(reply_bot.decide_planner_tools(
                "查文档", False, None, "chatA", "user1"))
            self.run_async(reply_bot.decide_planner_tools(
                "查文档", False, None, "chatB", "user1"))
        keys = list(reply_bot._DECISION_MEMO.keys())
        self.assertEqual(len(keys), 2)
        self.assertEqual({key[0] for key in keys}, {"chatA", "chatB"})

    def test_429_cooldown_is_per_chat(self) -> None:
        reply_bot._note_model_error(Exception("429 rate limit"), "chatA")
        self.assertTrue(reply_bot._model_blocked("chatA"))
        self.assertFalse(reply_bot._model_blocked("chatB"))


class TestP1(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_strip_mentions(self) -> None:
        self.assertEqual(
            strip_mentions("@智能小助手2 @biu++ 我们部门有哪些人"), "我们部门有哪些人")

    def test_normalize_slots_resolves_self_dept(self) -> None:
        async def fake_asker() -> str:
            return "创通易购-数据信息中心-开发组-前端组"

        out = self.run_async(normalize_slots(
            "我们部门有哪些人", {"dept": "我们部门"}, fake_asker, "dept_members"))
        self.assertEqual(out["dept"], "创通易购-数据信息中心-开发组-前端组")

    def test_permission_denied_markers(self) -> None:
        self.assertTrue(permission_denied(
            "只能查询自己的档案；查他人的部门/主管信息请联系管理员。"))
        self.assertFalse(permission_denied("姓名：张三\n部门：前端组"))

    def test_relationship_permission_hint(self) -> None:
        with patch.object(reply_bot, "_tool_user_detail", new_callable=AsyncMock,
                          return_value="只能查询自己的档案；查他人的部门/主管信息请联系管理员。"), \
                patch.object(reply_bot, "resolve_reference_llm",
                             new_callable=AsyncMock, return_value={"target_name": "张三"}):
            out = self.run_async(reply_bot.maybe_answer_relationship(
                "c", "u", "张三和我部门一样吗", None, "oid", None,
                slots={"target_ref": "张三", "attribute": "部门",
                       "comparison": "same"}))
        self.assertIn("需要管理员权限", out)


if __name__ == "__main__":
    unittest.main()
