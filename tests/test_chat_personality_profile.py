# -*- coding: utf-8 -*-
"""回归：问「根据聊天记录分析某人的性格画像」不能再只回通讯录卡片。"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402

CONTACT = "姓名：CharlesPan（陈潘）\n职位：后端开发工程师\n部门：后端组"
MESSAGES = [
    {"senderName": "CharlesPan（陈潘）", "createdAt": "2026-12-01 10:20:00",
     "text": "这个接口我今晚再复核一遍，怕边界条件漏了。"},
    {"senderName": "CharlesPan（陈潘）", "createdAt": "2026-12-02 09:10:00",
     "text": "我先把方案写下来，大家有意见直接改。"},
    {"senderName": "李四", "createdAt": "2026-12-02 09:12:00",
     "text": "这个接口我今晚再复核一遍，怕边界条件漏了。"},
]
TRAITS = {"traits": [{
    "name": "谨慎细致",
    "detail": "会主动复核自己负责的接口边界。",
    "evidence": ["这个接口我今晚再复核一遍，怕边界条件漏了。"],
}]}


def _llm_result(payload: dict):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(payload, ensure_ascii=False)))])


def _run(question: str, slots: dict, traits: dict | None = TRAITS,
         messages: list | None = None):
    async def _go():
        with patch.object(reply_bot, "display_name", return_value="测试用户"), \
             patch.object(reply_bot, "_tool_search_contact", AsyncMock(return_value=CONTACT)), \
             patch.object(reply_bot, "_tool_user_detail", AsyncMock(return_value=CONTACT)), \
             patch.object(reply_bot, "resolve_full_cid", AsyncMock(return_value="cid-full")), \
             patch.object(reply_bot, "_fetch_chat_msgs",
                          AsyncMock(return_value=(MESSAGES if messages is None else messages,
                                                  False))), \
             patch.object(reply_bot.ai_client.chat.completions, "create",
                          AsyncMock(return_value=_llm_result(traits or {"traits": []}))):
            return await reply_bot.maybe_answer_person_profile(
                "cid", "邹京龙", question, sender_id="oid-1", admin=True, slots=slots)
    return asyncio.run(_go())


class TestChatPersonalityProfile(unittest.TestCase):
    def test_trait_slot_triggers_chat_profile(self) -> None:
        self.assertTrue(reply_bot._wants_chat_profile(
            "分析一下陈潘的性格画像", {"attribute": "性格画像"}))
        self.assertTrue(reply_bot._wants_chat_profile(
            "根据聊天记录分析一下陈潘", {"attribute": ""}))

    def test_plain_profile_still_uses_contacts(self) -> None:
        self.assertFalse(reply_bot._wants_chat_profile("陈潘是谁", {"attribute": ""}))

    def test_domain_style_slot_triggers_chat_profile(self) -> None:
        """线上 badcase：总结某人「打台球的风格」被答成通讯录卡片。"""
        self.assertTrue(reply_bot._wants_chat_profile(
            "总结陈潘打台球的风格", {"attribute": "打台球的风格"}))
        out = _run("总结陈潘打台球的风格",
                   {"target_name": "陈潘", "attribute": "打台球的风格"})
        self.assertIn("谨慎细致", out)
        self.assertNotIn("后端开发工程师", out)

    def test_answer_is_grounded_in_target_messages(self) -> None:
        out = _run("根据聊天记录 分析一下陈潘的性格画像",
                   {"target_name": "陈潘", "attribute": "性格画像"})
        self.assertIn("谨慎细致", out)
        self.assertIn("这个接口我今晚再复核一遍", out)
        self.assertIn("抽样", out)
        self.assertNotIn("后端开发工程师", out)

    def test_other_speaker_same_text_is_not_evidence(self) -> None:
        out = _run("分析一下陈潘的性格画像",
                   {"target_name": "陈潘", "attribute": "性格画像"},
                   messages=[MESSAGES[2]])
        self.assertIn("没抽到这个人的发言", out)

    def test_fabricated_quote_is_dropped(self) -> None:
        out = _run("分析一下陈潘的性格画像",
                   {"target_name": "陈潘", "attribute": "性格画像"},
                   traits={"traits": [{
                       "name": "外向", "detail": "很爱表达。",
                       "evidence": ["我天生就是社牛，喜欢 allocator 资源"],
                   }]})
        self.assertIn("没有足够可引用的内容", out)
        self.assertNotIn("外向", out)

    def test_normal_question_returns_brief_profile(self) -> None:
        out = _run("陈潘是谁", {"target_name": "陈潘", "attribute": ""})
        self.assertIn("后端开发工程师", out)
        self.assertNotIn("抽样", out)


if __name__ == "__main__":
    unittest.main()
