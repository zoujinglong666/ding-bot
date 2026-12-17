# -*- coding: utf-8 -*-
"""回归：LLM 意图分类器的动态标注示例检索。

借鉴 semantic-router 的 utterance / Rasa 训练样例思路：
用「问法 → intent」示例覆盖长尾说法，而不是继续往规则层加正则。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.intent_exemplars import (  # noqa: E402
    INTENT_EXEMPLARS, INTENT_HINTS, ambiguous_intents, format_exemplars,
    retrieve_examples,
)
from app.intent.agent_intent import ALLOWED_INTENTS  # noqa: E402


class TestIntentExemplars(unittest.TestCase):
    def test_every_intent_has_exemplars(self) -> None:
        self.assertEqual(set(INTENT_EXEMPLARS), ALLOWED_INTENTS)
        for intent, examples in INTENT_EXEMPLARS.items():
            self.assertGreaterEqual(len(examples), 2, intent)

    def test_persona_question_retrieves_casual_chat(self) -> None:
        # 2026-12-08：群聊画像和吐槽统一归入 chitchat 闲聊域。
        for q in ("分析一下陈潘的性格画像",
                  "根据聊天记录分析一下李四的性格"):
            intents = [i for _, i in retrieve_examples(q)]
            self.assertIn("chitchat", intents, q)

    def test_role_count_retrieves_role_members(self) -> None:
        for q in ("我们公司有几个女运维", "公司有多少个女产品经理"):
            intents = [i for _, i in retrieve_examples(q)]
            self.assertIn("role_members", intents, q)

    def test_unspoken_and_speaker_stats_are_distinguished(self) -> None:
        self.assertIn("unspoken", [i for _, i in retrieve_examples("今天谁没发言")])
        self.assertIn("speaker_stats",
                      [i for _, i in retrieve_examples("今天谁发言最多")])

    def test_contact_question_retrieves_contact_info(self) -> None:
        intents = [i for _, i in retrieve_examples("张三的手机号发我")]
        self.assertIn("contact_info", intents)

    def test_each_intent_at_most_once(self) -> None:
        items = retrieve_examples("分析一下陈潘的性格画像", k=6)
        intents = [i for _, i in items]
        self.assertEqual(len(intents), len(set(intents)))

    def test_empty_question_returns_nothing(self) -> None:
        self.assertEqual(retrieve_examples(""), [])
        self.assertEqual(format_exemplars(""), "")

    def test_format_is_compact_labeled_lines(self) -> None:
        text = format_exemplars("今天谁没发言")
        self.assertIn("→ unspoken", text)
        bullet_lines = [ln for ln in text.splitlines() if ln.startswith("- ")]
        self.assertTrue(bullet_lines)
        self.assertTrue(all(" → " in ln for ln in bullet_lines
                            if "：" not in ln))

    def test_ambiguous_pair_gets_contrast_hint(self) -> None:
        """分差很小说明两可，应把两者的区别点摆给模型看。"""
        # 判据测行为，不绑死当前标注集里恰好有哪一对接近的示例。
        from unittest.mock import patch
        import app.agent_core.intent_exemplars as mod
        near = [(0.80, "speaker_stats", "谁发言最多"),
                (0.78, "unspoken", "谁没发言")]
        with patch.object(mod, "_best_per_intent", return_value=near):
            rivals = [i for i, _ in mod.ambiguous_intents("今天发言量排名")]
            self.assertIn("speaker_stats", rivals)
            self.assertIn("unspoken", rivals)
            text = format_exemplars("今天发言量排名")
        self.assertIn("易混淆对比", text)

    def test_unambiguous_question_has_no_contrast_block(self) -> None:
        text = format_exemplars("分析一下陈潘的性格画像")
        self.assertNotIn("易混淆对比", text)

    def test_ambiguous_requires_two_intents(self) -> None:
        self.assertEqual(ambiguous_intents(""), [])
        self.assertEqual(ambiguous_intents("zzzz"), [])

    def test_every_intent_has_hint(self) -> None:
        for intent in ALLOWED_INTENTS:
            self.assertTrue(INTENT_HINTS.get(intent), intent)

    def test_irrelevant_question_does_not_inject_noise(self) -> None:
        # 完全无关的短句不应强行塞示例
        self.assertEqual(retrieve_examples("zzzz"), [])


if __name__ == "__main__":
    unittest.main()
