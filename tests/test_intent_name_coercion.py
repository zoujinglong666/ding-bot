# -*- coding: utf-8 -*-
"""回归：模型给出的意图名归一（schema coercion）。

背景：LLM 偶尔吐出接近但未注册的意图名（persona / personal_profile /
chat_profile / wether_search）。旧逻辑直接判非法并降级规则初判，等于把一次
正确的语义判断丢掉；而规则层恰恰认不出长尾说法。现在的策略是：
- 先查别名表，再用词元覆盖率 / 字符相似度做受控归一；
- 两个阈值都偏高，宁可退回规则，也不要把模型的意思硬塞进错误意图。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intent.agent_intent import (  # noqa: E402
    ALLOWED_INTENTS, INTENT_ALIASES, _coerce_intent_name,
    _normalize_intent_result,
)

FALLBACK = {"intent": "general", "confidence": 0.5, "slots": {},
            "source": "rule", "evidence": []}


def _normalize(intent_name: str) -> dict:
    return _normalize_intent_result(
        {"intent": intent_name, "confidence": 0.9,
         "evidence": ["用户原话里提到了这个人"]},
        dict(FALLBACK), "分析一下陈潘的性格画像", "陈潘今天又加班到十点")


class TestCoerceIntentName(unittest.TestCase):
    def test_allowed_intents_are_stable(self) -> None:
        for intent in ALLOWED_INTENTS:
            self.assertEqual(_coerce_intent_name(intent), intent, intent)

    def test_aliases_all_point_to_allowed_intents(self) -> None:
        for alias, target in INTENT_ALIASES.items():
            self.assertIn(target, ALLOWED_INTENTS, alias)
            self.assertEqual(_coerce_intent_name(alias), target, alias)

    def test_common_model_drift_is_repaired(self) -> None:
        cases = {
            "persona": "person_profile",
            "personal_profile": "person_profile",
            # 2026-12-08：群聊画像归入闲聊域，旧意图名仍兼容到 chitchat。
            "chat_profile": "chitchat",
            "user_profile": "person_profile",
            "wether_search": "web_search",
            "search_web": "web_search",
            "perosn_profile": "person_profile",
            "doc_qa": "document_qa",
            "builds": "build",
            "meeting_minutes": "minutes",
            "coding": "code_qa",
        }
        for raw, want in cases.items():
            self.assertEqual(_coerce_intent_name(raw), want, raw)

    def test_case_and_separators_normalized(self) -> None:
        self.assertEqual(_coerce_intent_name("PERSON_PROFILE"), "person_profile")
        self.assertEqual(_coerce_intent_name("person profile"), "person_profile")
        self.assertEqual(_coerce_intent_name(" person-profile "), "person_profile")

    def test_vague_names_are_rejected(self) -> None:
        # 太泛的名字（members / person / group）不得硬贴到某个意图
        for raw in ("members", "person", "group", "who", "describe",
                    "summary", "xyzzy", ""):
            self.assertEqual(_coerce_intent_name(raw), "", raw)

    def test_repaired_intent_keeps_llm_source(self) -> None:
        out = _normalize("persona")
        self.assertEqual(out["intent"], "person_profile")
        # 归一成功说明语义判断来自模型，不能被当成规则兜底降级
        self.assertEqual(out["source"], "llm")

    def test_unrepairable_intent_falls_back_to_rule(self) -> None:
        out = _normalize("totally_made_up_intent")
        self.assertEqual(out["intent"], "general")
        self.assertEqual(out["source"], "rule-fallback")


if __name__ == "__main__":
    unittest.main()
