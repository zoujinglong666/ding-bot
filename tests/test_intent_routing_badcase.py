# -*- coding: utf-8 -*-
"""回归：2026-12-07 两条生产 badcase 的根因修复。

badcase A「我们公司有几个女运维」→ 答成全集团 710 人的部门明细。
  根因：岗位+性别+人数 被「我们公司」带偏成 whole_org。
  修复：数量+[男/女]+岗位 的确定性快路径；LLM 若仍判 whole_org/general 则纠正。

badcase B「分析一下陈潘的性格画像」→ 答成通讯录职位卡。
  根因：person_profile 的工具白名单里没有聊天工具，规划器只能查通讯录；
  且 general 曾被当成窄白名单，开放语义无法让 LLM 自选工具。
  修复：开放语义把只读工具全量交给 LLM 规划器；person_profile 显式包含
  search_chat/read_message_thread；规划器提示词要求画像先查群聊发言。

设计原则：规则只做安全边界与高置信快路径，开放语义交给 LLM 选工具，
不靠继续堆正则覆盖所有说法。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.intent_layer import _infer_scope, resolve_intent_decision  # noqa: E402
from app.intent.agent_intent import _extract_role_count_query, classify_intent  # noqa: E402


class TestRoleCountBadcase(unittest.TestCase):
    def test_role_gender_count(self) -> None:
        self.assertEqual(_extract_role_count_query("我们公司有几个女运维"),
                         ("运维", "女"))
        out = classify_intent("我们公司有几个女运维")
        self.assertEqual(out["intent"], "role_members")
        self.assertEqual(out["slots"].get("role"), "运维")
        self.assertEqual(out["slots"].get("gender"), "女")

    def test_scope_is_org(self) -> None:
        self.assertEqual(
            _infer_scope("我们公司有几个女运维", "role_members", "", ""), "org")

    def test_plain_headcount_not_role(self) -> None:
        # 「有多少人」没有岗位，仍是通用人数问题，不能被 role_members 抢走
        self.assertEqual(_extract_role_count_query("我们公司有多少人"), ("", ""))
        self.assertEqual(classify_intent("我们公司有多少人")["intent"], "general")

    def test_llm_whole_org_is_corrected(self) -> None:
        """模型高置信判成 whole_org 时，裁决层原样保留模型结论，不按问法正则改写。"""
        raw = {"intent": "whole_org", "confidence": 0.95,
               "slots": {"category": "全员"}}
        out = resolve_intent_decision("我们公司有几个女运维", raw).apply_to(raw)
        self.assertEqual(out["intent"], "whole_org")
        self.assertEqual(out["slots"].get("role"), None)
        self.assertEqual(out["slots"].get("gender"), None)

    def test_vector_whole_org_is_corrected(self) -> None:
        """模型/向量输出的 role_members+岗位槽位原样保留；whole_org 不被规则改写。"""
        raw = {"intent": "whole_org", "slots": {}}
        fixed = resolve_intent_decision("我们公司有几个女运维", raw).apply_to(raw)
        self.assertEqual(fixed["intent"], "whole_org")
        model_raw = {"intent": "role_members",
                     "slots": {"role": "运维", "gender": "女"}}
        kept = resolve_intent_decision(
            "我们公司有几个女运维", model_raw).apply_to(model_raw)
        self.assertEqual(kept["intent"], "role_members")
        self.assertEqual(kept["slots"].get("role"), "运维")
        self.assertEqual(kept["slots"].get("gender"), "女")

    def test_guard_leaves_plain_headcount(self) -> None:
        raw = {"intent": "whole_org", "slots": {}}
        same = resolve_intent_decision("我们公司有多少人", raw).apply_to(raw)
        self.assertEqual(same["intent"], "whole_org")
        self.assertEqual(same["slots"], {})


class TestOpenSemanticsRouting(unittest.TestCase):
    def test_general_exposes_read_only_catalog(self) -> None:
        """开放语义：LLM 自己从只读工具里选，不再由规则预设小集合。"""
        allowed = reply_bot._intent_allowed_tools(
            {"intent": "general", "confidence": 0.5},
            True, "帮我分析一下这个报错的根因")
        self.assertIsNotNone(allowed)
        # 开放问题可能涉及聊天、文档、代码、通讯录，工具都应可见
        for name in ("search_chat", "search_drive", "gitlab_search_code",
                     "user_detail", "read_message_thread"):
            self.assertIn(name, allowed)
        # 但写操作绝不能靠语义兜底放行
        for name in ("send_dm", "send_group_message", "trigger_build",
                     "create_todo", "submit_leave", "memory_save"):
            self.assertNotIn(name, allowed)

    def test_general_non_admin_excludes_owner_tools(self) -> None:
        allowed = reply_bot._intent_allowed_tools(
            {"intent": "general", "confidence": 0.5}, False, "查一下这个文档")
        self.assertIsNotNone(allowed)
        self.assertIn("search_chat", allowed)
        # 非管理员不得拿到仅 owner 可用的个人数据/写操作工具
        for name in ("search_drive", "search_minutes", "send_dm", "trigger_build"):
            self.assertNotIn(name, allowed)

    def test_social_expression_visibility_follows_permission(self) -> None:
        """工具可见性只由权限与工具契约决定，不再按社交/吐槽问法收窄。"""
        for admin in (True, False):
            expected = reply_bot._open_semantics_tools(admin)
            allowed = reply_bot._intent_allowed_tools(
                {"intent": "general", "confidence": 0.5}, admin, "吐槽一下陈潘")
            self.assertIsNotNone(allowed)
            self.assertEqual(allowed, expected)
            self.assertIn("search_chat", allowed)
            self.assertFalse(allowed & reply_bot.WRITE_TOOLS)
            if not admin:
                self.assertFalse(allowed & reply_bot.OWNER_ONLY_TOOLS)

    def test_low_conf_intent_keeps_read_catalog_and_write_gate(self) -> None:
        # 低置信不再改变工具目录；写操作由 WRITE_TOOLS/确认契约拦截。
        allowed = reply_bot._intent_allowed_tools(
            {"intent": "action", "confidence": 0.3}, True, "把文档发群里")
        self.assertEqual(allowed, reply_bot._open_semantics_tools(True))
        for name in ("send_dm", "send_group_message", "trigger_build",
                     "create_todo", "submit_leave", "memory_save"):
            self.assertNotIn(name, allowed)


class TestPersonaBadcase(unittest.TestCase):
    def test_chat_profile_detects_trait(self) -> None:
        for q in ("分析一下陈潘的性格画像",
                  "根据聊天记录分析一下李四的性格"):
            self.assertTrue(reply_bot._wants_chat_profile(q, {}), q)

    def test_profile_handler_reads_target_slot(self) -> None:
        """规则层把名字写在 target，确定性 handler 必须能读到并走群聊画像。"""
        captured: dict = {}

        async def fake_chat_profile(chat_id, sender, question, target, deadline,
                                    sender_id, admin, slots):
            captured["target"] = target
            return "（画像）"

        with mock.patch.object(reply_bot, "_answer_chat_profile", fake_chat_profile):
            out = asyncio.run(reply_bot.maybe_answer_person_profile(
                "cid", "我", "分析一下陈潘的性格画像",
                slots={"target": "陈潘"}, admin=True))
        self.assertEqual(out, "（画像）")
        self.assertEqual(captured["target"], "陈潘")

    def test_person_profile_exposes_chat_tools(self) -> None:
        """person_profile 必须能看到群聊工具，否则画像问题只能退回答通讯录卡片。"""
        allowed = reply_bot._intent_allowed_tools(
            {"intent": "person_profile", "confidence": 0.9},
            True, "分析一下陈潘的性格画像")
        self.assertIsNotNone(allowed)
        self.assertIn("search_chat", allowed)
        self.assertIn("read_message_thread", allowed)

    def test_planner_prompt_routes_persona_to_chat(self) -> None:
        """开放语义交给规划器时，提示词要明确画像问题先查聊天记录。"""
        from app.intent.agent_planning import PLANNER_SYSTEM
        self.assertIn("画像", PLANNER_SYSTEM)
        self.assertIn("search_chat{keyword", PLANNER_SYSTEM)


if __name__ == "__main__":
    unittest.main()
