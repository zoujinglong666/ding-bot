# -*- coding: utf-8 -*-
"""回归：吐槽/调侃类请求不能被当作查档案，低质量意图不得直达执行。

日志 badcase（2026-12-07 18:33, trace=tdfc0d1d4）：
「吐槽一下陈潘和赖福彬」被判 general + conf=0.6 + person 槽位 + plan，
规划器误调两次 search_contact，把两人的职位当「吐槽素材」发回群里。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.confidence import calibrate  # noqa: E402
from app.intent.agent_intent import (  # noqa: E402
    INTENT_SYSTEM_PROMPT, SOCIAL_EXPRESSION_RE,
)

QUESTION = "吐槽一下陈潘和赖福彬"

BAD_INTENT = {
    "source": "llm",
    "intent": "general",
    "confidence": 0.6,
    "evidence": [{"quote": "吐槽一下陈潘和赖福彬", "supports": "吐槽请求"}],
    "competing_intents": [
        {"intent": "chitchat", "why_rejected": "想查公开信息"},
        {"intent": "person_profile", "why_rejected": "不是查档案"},
    ],
    "ambiguity": {"type": "missing_slot", "detail": ""},
    "next_action": "commit",
    "plan": [{"step": 1, "action": "probe_data", "purpose": "查公开信息当素材"}],
    "slots": {"target_ref": "陈潘, 赖福彬", "person": "陈潘, 赖福彬"},
}


class TestIntentPrecision(unittest.TestCase):
    def test_social_expression_regex_matches(self) -> None:
        self.assertTrue(SOCIAL_EXPRESSION_RE.search(QUESTION))
        self.assertTrue(SOCIAL_EXPRESSION_RE.search("调侃一下张三"))
        self.assertTrue(SOCIAL_EXPRESSION_RE.search("说说陈潘的可笑之处"))
        self.assertFalse(SOCIAL_EXPRESSION_RE.search("查一下陈潘的职位"))
        self.assertFalse(SOCIAL_EXPRESSION_RE.search("陈潘的部门是什么"))

    def test_social_expression_never_exposes_contact_tools(self) -> None:
        """工具可见性只由权限与工具契约决定：社交问法/低置信不再收窄目录。"""
        for admin in (True, False):
            expected = reply_bot._open_semantics_tools(admin)
            for conf in (0.3, 0.6, 0.95):
                intent = dict(BAD_INTENT, confidence=conf)
                for subs in ([], [{"text": "吐槽"}, {"text": "评价"}]):
                    with self.subTest(admin=admin, conf=conf, subs=len(subs)):
                        allowed = reply_bot._intent_allowed_tools(
                            dict(intent, sub_questions=subs), admin, QUESTION)
                        self.assertEqual(allowed, expected)
                        self.assertFalse(allowed & reply_bot.WRITE_TOOLS)
                        if not admin:
                            self.assertFalse(allowed & reply_bot.OWNER_ONLY_TOOLS)

    def test_general_whitelist_is_read_only(self) -> None:
        """开放语义交给 LLM 自选工具：只读工具全量可见，写操作仍被挡住。"""
        intent = {"intent": "general", "confidence": 0.95,
                  "slots": {"doc": "排期文档"}, "plan": []}
        allowed = reply_bot._intent_allowed_tools(intent, True, "找一下排期文档")
        self.assertIsNotNone(allowed)
        self.assertIn("search_chat", allowed)
        self.assertIn("search_drive", allowed)
        for name in ("send_dm", "send_group_message", "trigger_build",
                     "create_todo", "submit_leave", "memory_save"):
            self.assertNotIn(name, allowed)

    def test_person_only_plan_is_not_actionable(self) -> None:
        """只有 person/target 槽位 + plan 不再跳过澄清。"""
        out = calibrate(BAD_INTENT, route_agreement="disagree")
        self.assertIn("person_only_plan_not_actionable", out["reasons"])
        self.assertNotIn("actionable_plan", out["reasons"])
        self.assertFalse(reply_bot._intent_actionable(BAD_INTENT))

    def test_action_slot_plan_still_actionable(self) -> None:
        """原 badcase「今天谁请假了」有 action 槽位，仍跳过澄清。"""
        intent = dict(BAD_INTENT, next_action="ask_clarify",
                      slots={"time": "今天", "action": "query_leave"})
        out = calibrate(intent, route_agreement="disagree")
        self.assertIn("actionable_plan", out["reasons"])
        self.assertNotIn("should_clarify", out)
        self.assertTrue(reply_bot._intent_actionable(intent))
        self.assertTrue(reply_bot._clarify_is_executable(intent, QUESTION))

    def test_intent_prompt_defines_chitchat_and_social_rule(self) -> None:
        # 闲聊域在提示词里换过写法，判据是语义不漂移：寒暄/吐槽/画像都在
        # chitchat，且不借 person/target 槽位去查通讯录。
        self.assertIn("chitchat 寒暄/情绪/吐槽/调侃/人物画像", INTENT_SYSTEM_PROMPT)
        self.assertIn("casual_mode=social|banter|persona_observation",
                      INTENT_SYSTEM_PROMPT)
        self.assertIn("寒暄/闲聊/情绪/吐槽/画像一律 chitchat", INTENT_SYSTEM_PROMPT)
        self.assertIn("禁止查通讯录", INTENT_SYSTEM_PROMPT)

    def test_intent_prompt_merges_casual_into_chitchat(self) -> None:
        # 闲聊域必须只有一个入口：寒暄/情绪/吐槽/画像都进 chitchat，
        # 不能继续留在 general 或 person_profile，否则工具链又会去查通讯录。
        self.assertIn("寒暄/闲聊/情绪/吐槽/画像一律 chitchat，不放这里",
                      INTENT_SYSTEM_PROMPT)
        self.assertIn("问群主性格/偏好 → chitchat(casual_mode=persona_observation)",
                      INTENT_SYSTEM_PROMPT)
        self.assertIn("分析性格/画像/人设/根据聊天记录看某人是什么样的人 → "
                      "chitchat(persona_observation)", INTENT_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
