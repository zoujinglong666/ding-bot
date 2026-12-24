# -*- coding: utf-8 -*-
"""回归：意图清单单一数据源，以及三层白名单的一致性。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.intent_exemplars import (  # noqa: E402
    ALLOWED_INTENTS, INTENT_EXEMPLARS, INTENT_HINTS, all_intents,
)
from app.agent_core.intent_layer import (  # noqa: E402
    _FAST_PATH_INTENTS, _INTENT_SCOPE,
    INTENT_TOOLS as LAYER_TOOLS,
)
from app.agent_core.semantic_router import (  # noqa: E402
    EXPANDED_ROUTE_INTENTS, ROUTE_EXAMPLES, SAFE_ROUTE_INTENTS,
)
from app.intent.agent_intent import INTENT_TOOLS  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.runtime.reply_bot import OWNER_ONLY_TOOLS, TOOL_REGISTRY, WRITE_TOOLS  # noqa: E402

# 只由确定性快路径消费、LLM 不会输出的历史意图，不进 ALLOWED_INTENTS。
LEGACY_FAST_PATH_INTENTS = {"group_owner", "top_leader"}
# 向量层白名单里刻意不走快路径、交给 planner 取证的意图。
PLANNER_ONLY_ROUTE_INTENTS = {"speaker_stats", "unspoken", "code_qa"}


class TestSingleIntentSource(unittest.TestCase):
    def test_all_derived_from_exemplars(self) -> None:
        names = set(all_intents())
        self.assertEqual(names, set(INTENT_EXEMPLARS))
        self.assertEqual(names, set(INTENT_HINTS))
        self.assertEqual(names, set(ALLOWED_INTENTS))
        self.assertEqual(len(names), len(all_intents()), "意图表有重复键")

    def test_every_intent_has_hint_and_examples(self) -> None:
        for intent in all_intents():
            with self.subTest(intent=intent):
                self.assertTrue(INTENT_HINTS[intent].strip())
                self.assertGreaterEqual(len(INTENT_EXEMPLARS[intent]), 2)


class TestWhitelistConsistency(unittest.TestCase):
    def test_tool_buckets_are_registered_intents(self) -> None:
        self.assertLessEqual(set(INTENT_TOOLS), set(ALLOWED_INTENTS))
        self.assertLessEqual(set(LAYER_TOOLS) - LEGACY_FAST_PATH_INTENTS,
                             set(ALLOWED_INTENTS))
        self.assertLessEqual(set(_INTENT_SCOPE) - LEGACY_FAST_PATH_INTENTS,
                             set(ALLOWED_INTENTS))
        self.assertLessEqual(SAFE_ROUTE_INTENTS, set(ALLOWED_INTENTS))

    def test_all_tools_exist_in_registry(self) -> None:
        for bucket in (INTENT_TOOLS, LAYER_TOOLS):
            for intent, tools in bucket.items():
                with self.subTest(intent=intent):
                    self.assertLessEqual(set(tools), set(TOOL_REGISTRY))

    def test_fast_path_intents_have_tools(self) -> None:
        for intent in _FAST_PATH_INTENTS:
            with self.subTest(intent=intent):
                self.assertTrue(INTENT_TOOLS.get(intent) or LAYER_TOOLS.get(intent))

    def test_safe_route_locked_to_gold_set(self) -> None:
        # action 需要模型判断写操作，不在向量安全快路径白名单内。
        self.assertEqual(SAFE_ROUTE_INTENTS, set(ROUTE_EXAMPLES) - {"action"})
        # 有意设计：这两个意图要对真实消息取证，走 planner 而不是确定性快路径。
        # 锁定差值，防止以后新增/删除白名单时悄悄改变行为。
        expanded_planner = EXPANDED_ROUTE_INTENTS - set(_FAST_PATH_INTENTS)
        self.assertEqual(SAFE_ROUTE_INTENTS - _FAST_PATH_INTENTS,
                         PLANNER_ONLY_ROUTE_INTENTS | expanded_planner)

    def test_chitchat_does_not_query_data(self) -> None:
        # 2026-12-24 修正：提示词规则 9 要求 persona_observation 指向本群聊天记录，
        # 白名单补 search_chat 消除规则↔能力矛盾；仍禁止 search_web/写工具/管理员工具。
        self.assertEqual(INTENT_TOOLS["chitchat"], {"memory_search", "search_chat"})
        self.assertLessEqual(INTENT_TOOLS["chitchat"], set(TOOL_REGISTRY))
        self.assertFalse(INTENT_TOOLS["chitchat"] & WRITE_TOOLS)
        self.assertFalse(INTENT_TOOLS["chitchat"] & OWNER_ONLY_TOOLS)


class TestPromptCost(unittest.TestCase):
    def test_available_actions_trimmed_by_rule_prior(self) -> None:
        seen: dict[str, str] = {}

        async def fake_text(role, *, system=None, user=None, **kwargs):
            seen["user"] = user or ""
            return ('{"intent":"leader","confidence":0.9,"slots":{},'
                    '"evidence":[],"plan":[],"next_action":"commit"}')

        q = f"我的主管是谁 prompt裁剪{time.time_ns()}"
        with patch.object(rb, "_langchain_text", fake_text):
            asyncio.run(rb.classify_intent_llm(q, "sender", "oid"))
        user = seen["user"]
        self.assertIn("contacts", user)
        # 与 leader 无关的工具不再进入 prompt
        self.assertNotIn("trigger_build", user)
        self.assertNotIn("send_dm", user)
        self.assertNotIn("create_calendar_event", user)


if __name__ == "__main__":
    unittest.main()
