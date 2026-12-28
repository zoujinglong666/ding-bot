# -*- coding: utf-8 -*-
"""长期记忆别名进入意图/规划并在查人/私聊前解析（「强总」→「叶智强」）。"""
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

from app.runtime import reply_bot  # noqa: E402


class _FakeRouter:
    def __init__(self, atoms):
        self.atoms = atoms

    def recall_layers(self, ns, query="", limit=5):
        return {"atoms": list(self.atoms), "episodes": [], "procedures": []}


class TestMemoryAlias(unittest.IsolatedAsyncioTestCase):
    async def test_contacts_search_resolves_memory_alias_before_failing(self) -> None:
        atoms = [{"kind": "Fact", "content": "强总是叶智强，他的专属机器人是美女小秘书"}]
        ctx = {"chat_id": "cid-alias", "sender": "邹京龙",
               "sender_id": "u1", "question": "跟强总私聊发条信息"}
        calls: list[dict] = []

        async def fake_search(payload, _ctx):
            calls.append(dict(payload))
            if payload.get("name") == "强总":
                return "没有找到「强总」相关的人员/部门信息"
            if payload.get("name") == "叶智强":
                return "查到 1 位人员：\n- 叶智强（Soren） | 职位: 前端开发工程师"
            return "没有找到"

        with patch.object(reply_bot, "get_memory_router", return_value=_FakeRouter(atoms)), \
                patch.object(reply_bot, "resolve_reference_llm",
                             AsyncMock(return_value={
                                 "target_name": "叶智强", "target_type": "person"})), \
                patch.object(reply_bot, "_tool_search_contact", side_effect=fake_search):
            out = await reply_bot._tool_contacts(
                {"scope": "search", "name": "强总"}, ctx)
        self.assertIn("强总", out)
        self.assertIn("叶智强", out)
        self.assertIn("按长期记忆解析", out)
        self.assertEqual([c.get("name") for c in calls], ["强总", "叶智强"])

    async def test_send_dm_resolves_memory_alias_before_dws(self) -> None:
        atoms = [{"kind": "Fact", "content": "强总是叶智强，他的专属机器人是美女小秘书"}]
        ctx = {"chat_id": "cid-alias-dm", "sender": "邹京龙",
               "sender_id": "u1", "question": "跟强总私聊发条信息"}
        with patch.object(reply_bot, "get_memory_router", return_value=_FakeRouter(atoms)), \
                patch.object(reply_bot, "resolve_reference_llm",
                             AsyncMock(return_value={
                                 "target_name": "叶智强", "target_type": "person"})), \
                patch.object(reply_bot, "run_dws",
                             AsyncMock(return_value='{"ok": true, "messageId": "m1"}')) as dws:
            out = await reply_bot._tool_send_dm({"name": "强总", "text": "这里有香蕉"}, ctx)
        self.assertIn("已私聊发送成功", out)
        cmd = dws.await_args.args[0]
        self.assertIn("叶智强", cmd)
        self.assertNotIn("强总", cmd)

    async def test_batch_send_dm_resolves_each_alias_before_dws(self) -> None:
        atoms = [{"kind": "Fact", "content": "强总是叶智强，他的专属机器人是美女小秘书"}]
        ctx = {"chat_id": "cid-alias-batch", "sender": "邹京龙",
               "sender_id": "u1", "question": "跟强总和陈潘私聊发条信息"}
        calls: list[list] = []

        async def fake_dws(cmd, timeout=60, stdin_text=None):
            calls.append(list(cmd))
            return '{"ok": true, "messageId": "m1"}'

        with patch.object(reply_bot, "get_memory_router", return_value=_FakeRouter(atoms)), \
                patch.object(reply_bot, "resolve_reference_llm",
                             AsyncMock(return_value={
                                 "target_name": "叶智强", "target_type": "person"})), \
                patch.object(reply_bot, "run_dws", side_effect=fake_dws):
            out = await reply_bot._tool_send_dm(
                {"names": ["强总", "陈潘"], "text": "这里有香蕉"}, ctx)
        self.assertIn("已私聊发送成功", out)
        self.assertEqual(len(calls), 2)
        targets = {c[c.index("--user-query") + 1] for c in calls}
        self.assertEqual(targets, {"叶智强", "陈潘"})

    async def test_memory_block_guidance_and_intent_planner_injection(self) -> None:
        block = reply_bot.memory_prompt_block.__doc__ or ""
        self.assertIsInstance(block, str)
        captured: list[str] = []

        async def fake_text(purpose, **kwargs):
            captured.append(str(kwargs.get("user") or kwargs.get("messages") or ""))
            if purpose == "intent":
                return json.dumps({
                    "intent": "chitchat", "confidence": 0.9,
                    "evidence": [{"quote": "强总", "supports": "称呼"}],
                    "slots": {}, "next_action": "commit"}, ensure_ascii=False)
            return '{"need_tools":false,"goal":"回应","steps":[]}'

        with patch.object(reply_bot, "memory_prompt_block",
                          return_value="MODEL_MEMORY_ALIAS 强总=叶智强"), \
                patch.object(reply_bot, "get_memory_router",
                             return_value=_FakeRouter([])), \
                patch.object(reply_bot, "_langchain_text",
                             AsyncMock(side_effect=fake_text)), \
                patch.object(reply_bot, "_model_blocked", return_value=False), \
                patch.object(reply_bot, "decide_planner_tools",
                             AsyncMock(return_value=None)):
            await reply_bot.classify_intent_llm(
                "跟强总私聊发条信息", "邹京龙", "u1",
                deadline=time.monotonic() + 30, context="",
                chat_id=f"cid-alias-prompt-{time.time_ns()}", is_admin_user=True)
            plan = await reply_bot._make_plan(
                "cid-alias-plan", "邹京龙", "跟强总私聊发条信息",
                deadline=time.monotonic() + 30, is_admin_user=True,
                intent_hint="", intent_decision={})
        self.assertIsNotNone(plan)
        self.assertEqual(len(captured), 2)
        self.assertIn("MODEL_MEMORY_ALIAS", captured[0])
        self.assertIn("MODEL_MEMORY_ALIAS", captured[1])


if __name__ == "__main__":
    unittest.main()