# -*- coding: utf-8 -*-
"""2026-12-24 黄金：200 字符核心 + 代码派生工具/能力/输出契约，能力与工具直出。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.capabilities import CAPABILITIES, resolve_route  # noqa: E402
from app.agent_core.compact_prompt import (  # noqa: E402
    CORE_PROMPT, OUTPUT_FIELDS, build_capability_index, build_compact_prompt,
    build_output_schema, build_tool_catalog, capability_from_tool_call,
    validate_tool_decision,
)
from app.agent_core.delivery.coverage import ENFORCEABLE_INTENTS  # noqa: E402
from app.agent_core.fast_path_guards import GUARD_JUDGMENT_SOURCE  # noqa: E402
from app.agent_core.intent_admission import ALLOW, CONTENT_EVIDENCE_REASON, check  # noqa: E402
from app.agent_core.intent_exemplars import INTENT_EXEMPLARS  # noqa: E402
from app.agent_core.intent_layer import INTENT_TOOLS, _FAST_PATH_INTENTS  # noqa: E402
from app.runtime.reply_bot import INTENT_ROUTES, TOOL_REGISTRY, _open_semantics_tools  # noqa: E402


class TestCompactCapability(unittest.TestCase):
    def test_core_prompt_is_under_200_chars(self) -> None:
        self.assertLessEqual(len(CORE_PROMPT), 200)
        # 核心不枚举 32 个标签/195 条示例，也不塞领域消歧规则
        for name in ("speaker_stats", "unspoken", "role_members", "pipeline_status"):
            self.assertNotIn(name, CORE_PROMPT)
        self.assertNotIn("悟空", CORE_PROMPT)

    def test_catalog_and_schema_derived_from_code(self) -> None:
        allowed = _open_semantics_tools(False)
        catalog = build_tool_catalog(TOOL_REGISTRY, allowed)
        self.assertIn("fetch_url: 直接抓取指定公开 URL", catalog)
        self.assertIn("[必填:url]", catalog)
        self.assertNotIn("send_dm", catalog)  # 写工具不进只读目录
        schema = build_output_schema()
        self.assertEqual(schema.count('":'), len(OUTPUT_FIELDS))
        self.assertIn('"capability":string', schema)
        self.assertIn('"tool":string', schema)
        index = build_capability_index()
        self.assertEqual(len(index.splitlines()), len(CAPABILITIES))
        self.assertNotIn("制度/流程/政策", index)  # 不复制标签语义描述
        prompt = build_compact_prompt(TOOL_REGISTRY, allowed)
        self.assertTrue(prompt.startswith(CORE_PROMPT))
        self.assertLess(len(prompt), 4000)  # 远小于旧 7676 字符

    def test_tool_decision_contract(self) -> None:
        ok = validate_tool_decision(
            {"capability": "document_qa", "tool": "search_drive",
             "params": {"query": "社保"}}, TOOL_REGISTRY)
        self.assertTrue(ok.valid, ok.issues)
        self.assertEqual(ok.params["query"], "社保")
        self.assertFalse(ok.requires_confirmation)

        missing = validate_tool_decision(
            {"capability": "document_qa", "tool": "search_drive", "params": {}}, TOOL_REGISTRY)
        self.assertFalse(missing.valid)
        self.assertIn("缺少必填参数", " ".join(missing.issues))

        bad_cap = validate_tool_decision(
            {"capability": "not_registered", "tool": "search_drive",
             "params": {"query": "社保"}}, TOOL_REGISTRY)
        self.assertFalse(bad_cap.valid)

        wrong_tool = validate_tool_decision(
            {"capability": "speaker_stats", "tool": "search_drive",
             "params": {"query": "社保"}}, TOOL_REGISTRY)
        self.assertFalse(wrong_tool.valid)
        self.assertIn("白名单", " ".join(wrong_tool.issues))

        write = validate_tool_decision(
            {"capability": "action", "tool": "send_dm",
             "params": {"name": "陈潘", "text": "hi"}}, TOOL_REGISTRY)
        self.assertTrue(write.valid, write.issues)
        self.assertTrue(write.requires_confirmation)  # I6：只标记挂起，不执行

    def test_single_route_contract_consistent_with_derived_views(self) -> None:
        for name, cap in CAPABILITIES.items():
            route = resolve_route({"capability": name, "intent": "general"})
            self.assertEqual(route.tools, INTENT_TOOLS[name])
            self.assertEqual(route.coverage_enforced, name in ENFORCEABLE_INTENTS)
            self.assertEqual(route.fast_answer, name in _FAST_PATH_INTENTS)
            if cap.route:
                self.assertIn(name, INTENT_ROUTES)
                self.assertEqual(route.route, INTENT_ROUTES[name][0])
        # 未知能力不按 tag 猜路由
        self.assertFalse(resolve_route({"capability": "unknown_cap", "intent": "general"}).valid)
        # 标签退为观测
        r = resolve_route({"capability": "speaker_stats", "intent": "general",
                           "intent_raw": "general"})
        self.assertEqual(r.capability, "speaker_stats")
        self.assertEqual(r.intent_raw, "general")

    def test_disambiguation_stays_in_code(self) -> None:
        """压缩提示词不接管模型分不出的消歧：仍由 guards / chat_evidence_need 裁决。"""
        self.assertIn("guard_pipeline_log", GUARD_JUDGMENT_SOURCE)
        self.assertIn("guard_pipeline_status", GUARD_JUDGMENT_SOURCE)
        self.assertGreaterEqual(len(INTENT_EXEMPLARS), 32)  # 只作观测/向量召回素材
        vr = {"accepted": True, "intent": "speaker_stats", "score": 0.93, "margin": 0.2}
        defer = check("根据你今天一天的观察 群里哪位机器人最亮眼", vr)
        self.assertEqual(defer.action, "defer")
        self.assertEqual(defer.reason, CONTENT_EVIDENCE_REASON)
        self.assertEqual(defer.evidence["capability"], "speaker_stats")
        allow = check("今天谁发言最多", vr)
        self.assertEqual(allow.action, ALLOW)
        self.assertEqual(allow.evidence["capability"], "speaker_stats")

    def test_optin_compact_prompt_used_by_intent_layer(self) -> None:
        """开关打开时 classify_intent_llm 使用代码派生系统提示词，不注入标签示例。"""
        import asyncio
        from unittest.mock import patch
        from app.runtime import reply_bot
        from app.agent_core.compact_prompt import CORE_PROMPT

        seen: dict = {}

        async def fake_text(role, *, system=None, user=None, **kwargs):
            seen["system"], seen["user"] = system, user
            return '{"capability":"speaker_stats","confidence":0.95,' \
                   '"evidence":[{"quote":"今天谁发言最多","supports":"最多"}]}'

        with patch.object(reply_bot, "COMPACT_INTENT_PROMPT", True), \
                patch.object(reply_bot, "_langchain_text", fake_text):
            out = asyncio.run(reply_bot.classify_intent_llm(
                "今天谁发言最多", sender="测试", sender_id="u1",
                chat_id="compact-test", is_admin_user=False))
        self.assertTrue(seen["system"].startswith(CORE_PROMPT))
        self.assertIn("<tools>", seen["system"])
        self.assertIn("<capabilities>", seen["system"])
        self.assertIn("<output>", seen["system"])
        self.assertNotIn("相似标注示例", seen["user"])
        self.assertEqual(out["capability"], "speaker_stats")
        self.assertEqual(out["intent"], "speaker_stats")

    def test_capability_derived_from_autonomous_tool_call(self) -> None:
        """同源能力由结构化 tool + params 派生，不靠 32 个 tag 枚举区分。"""
        cases = [
            ({"tool": "contacts", "params": {"scope": "search", "role": "行政主管"}}, "role_members"),
            ({"tool": "contacts", "params": {"scope": "search", "dept": "研发中心"}}, "dept_members"),
            ({"tool": "contacts",
              "params": {"scope": "search", "criteria_include": ["董事长", "副总裁"]}}, "executives"),
            ({"tool": "contacts",
              "params": {"scope": "profile", "target_ref": "我", "relation": "主管"}}, "leader"),
            ({"tool": "contacts",
              "params": {"scope": "profile", "target_ref": "王五", "relation": "上级"}}, "relationship"),
            ({"tool": "contacts", "params": {"scope": "search", "phone": "13800000000"}}, "contact_info"),
            ({"tool": "contacts", "params": {"scope": "group"}}, "group_members"),
            ({"tool": "search_drive",
              "params": {"query": "利益申报", "target": "本群"}}, "document_send"),
            ({"tool": "search_drive", "params": {"query": "排期文档"}}, "document_qa"),
            ({"tool": "search_chat", "params": {"content_need": "count"}}, "speaker_stats"),
            ({"tool": "search_chat",
              "params": {"content_need": "count", "mode": "unspoken"}}, "unspoken"),
            ({"tool": "send_dm", "params": {"name": "陈潘", "text": "hi"}}, "action"),
            ({"tool": "unknown_tool", "params": {}}, ""),
        ]
        for call, want in cases:
            self.assertEqual(capability_from_tool_call(call), want, call)


if __name__ == "__main__":
    unittest.main()
