# -*- coding: utf-8 -*-
"""群成员子集（机器人/真人/全部）：模型槽位 + 路由型能力禁止向量跳过模型。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import intent_admission, semantic_router  # noqa: E402
from app.agent_core.capabilities import CAPABILITIES  # noqa: E402
from app.agent_core.member_kind import normalize_member_kind  # noqa: E402
from app.intent import agent_intent  # noqa: E402
from app.tools import chat_tools  # noqa: E402


def _roster():
    ci = {"title": "AI 应用开发交流", "ownerNick": "群主"}
    users = [{"name": "真甲", "role": "群管理员"}, {"name": "真乙"}]
    bots = [{"name": "小钉"}, {"name": "小秘书"}, {"name": "小助手2"}]
    return ci, users, bots, True


class TestMemberKindSlot(unittest.TestCase):
    def test_alias_normalized_to_controlled_enum(self) -> None:
        self.assertEqual(normalize_member_kind("机器人"), "bot")
        self.assertEqual(normalize_member_kind("bots"), "bot")
        self.assertEqual(normalize_member_kind("真人"), "human")
        self.assertEqual(normalize_member_kind("全部"), "all")
        self.assertEqual(normalize_member_kind("乱写"), "")

    def test_model_result_keeps_member_kind_only_as_controlled(self) -> None:
        q = "群内有几个机器人 分别是哪几个"
        raw = {"intent": "group_members", "confidence": 0.9,
               "slots": {"member_kind": "机器人"},
               "evidence": [{"quote": q, "supports": "机器人子集"}]}
        out = agent_intent._normalize_intent_result(
            raw, agent_intent.classify_intent(q), q)
        self.assertEqual((out.get("slots") or {}).get("member_kind"), "bot")
        bad = dict(raw, slots={"member_kind": "bogus"})
        out2 = agent_intent._normalize_intent_result(
            bad, agent_intent.classify_intent(q), q)
        self.assertNotIn("member_kind", out2.get("slots") or {})

    def test_vector_route_cannot_skip_model_for_routed_member_intent(self) -> None:
        q = "群内有几个机器人 分别是哪几个"
        vr = semantic_router.route(q)
        verdict = intent_admission.check(q, vr)
        self.assertEqual(verdict.action, "defer")
        self.assertEqual(verdict.reason, intent_admission.MODEL_SEMANTICS_REASON)
        self.assertFalse(CAPABILITIES["group_members"].vector_route)
        # 无确定性路由的统计意图仍允许向量高置信直通
        allow_vr = {"accepted": True, "intent": "speaker_stats",
                    "score": 1.0, "margin": 0.3}
        self.assertEqual(
            intent_admission.check("今天谁发言最多", allow_vr).action, "allow")

    def test_bot_subset_answer_count_and_names_only(self) -> None:
        async def fake_cid(cid):
            return cid

        async def fake_roster(full):
            return _roster()

        with patch.object(chat_tools, "resolve_full_cid", fake_cid), \
                patch.object(chat_tools, "_group_roster", fake_roster):
            out = asyncio.run(chat_tools._tool_list_group_members(
                {"member_kind": "bot"}, {"chat_id": "c1"}))
        self.assertIn("共有 3 个机器人", out)
        for name in ("小钉", "小秘书", "小助手2"):
            self.assertIn(name, out)
        self.assertNotIn("真甲", out)
        self.assertNotIn("真乙", out)
        self.assertNotIn("群主", out)

    def test_human_subset_and_slots_path(self) -> None:
        async def fake_cid(cid):
            return cid

        async def fake_roster(full):
            return _roster()

        with patch.object(chat_tools, "resolve_full_cid", fake_cid), \
                patch.object(chat_tools, "_group_roster", fake_roster):
            human = asyncio.run(chat_tools._tool_list_group_members(
                {}, {"chat_id": "c1", "slots": {"member_kind": "human"}}))
            all_out = asyncio.run(chat_tools._tool_list_group_members(
                {}, {"chat_id": "c1"}))
        self.assertIn("共有 2 位成员（不含机器人）", human)
        self.assertIn("真甲", human)
        self.assertNotIn("小钉", human)
        self.assertIn("成员 2 人", all_out)
        self.assertIn("机器人 3 个", all_out)


if __name__ == "__main__":
    unittest.main()