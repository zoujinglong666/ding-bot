# -*- coding: utf-8 -*-
"""2026-12-24 日志回放黄金用例：意图识别质量五项改进（I4/证据优先）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.capabilities import CAPABILITIES  # noqa: E402
from app.agent_core.confidence import calibrate  # noqa: E402
from app.agent_core.intent_admission import CONTENT_EVIDENCE_REASON, check  # noqa: E402
from app.agent_core.policies import RoleplayComparePolicy  # noqa: E402
from app.agent_core.semantic import resolve_semantic  # noqa: E402
from app.runtime import reply_bot  # noqa: E402


class _Deps:
    _ROLEPLAY_COMPARE_RE = reply_bot._ROLEPLAY_COMPARE_RE

    def _ask_text(self, q):
        return q


class TestIntentQuality(unittest.TestCase):
    def test_roleplay_policy_denies_evidence_questions(self) -> None:
        """P1 黄金：模型给了取证计划或 content_need 时，roleplay 快路径不得劫持。"""
        policy = RoleplayComparePolicy(_Deps())
        cases = [
            ("你分析一下哪家的机器人 反应速度最快 回答的最好 如实回答 不要掺杂你们硅基人类的情感",
             {"intent": "general", "confidence": 0.7, "source": "llm",
              "plan": [{"step": 1, "action": "probe_data", "input": {"tool": "search_chat"}}]}),
            ("根据你今天一天的观察 群里哪位机器人最亮眼",
             {"intent": "chitchat", "confidence": 0.85, "source": "llm",
              "slots": {"casual_mode": "banter", "content_need": "summary"}}),
        ]
        for q, intent in cases:
            ctx = {"semantic": resolve_semantic(q, intent)}
            self.assertIsNone(policy.match(q, ctx), q[:30])

    def test_roleplay_policy_keeps_fiction(self) -> None:
        """纯虚构类比仍命中角色扮演快路径。"""
        policy = RoleplayComparePolicy(_Deps())
        q = "假如你和另一个机器人打谁赢，分别是什么角色"
        intent = {"intent": "chitchat", "confidence": 0.9, "source": "llm", "slots": {}}
        self.assertIsNotNone(policy.match(q, {"semantic": resolve_semantic(q, intent)}))

    def test_chitchat_has_chat_evidence_tool(self) -> None:
        """P2 黄金：提示词规则 9 要求 persona 查聊天记录，能力白名单必须一致。"""
        self.assertIn("search_chat", CAPABILITIES["chitchat"].tools)

    def test_content_need_defers_vector_route(self) -> None:
        """内容型问题即使向量高置信命中，也交回意图模型。"""
        vr = {"accepted": True, "intent": "speaker_stats", "score": 0.92, "margin": 0.2}
        verdict = check("根据你今天一天的观察 群里哪位机器人最亮眼", vr)
        self.assertEqual(verdict.action, "defer")
        self.assertEqual(verdict.reason, CONTENT_EVIDENCE_REASON)

    def test_creative_not_mention_all(self) -> None:
        """P3 黄金：逐人创作不是艾特全群广播（不触发写确认挂起）。"""
        self.assertFalse(reply_bot._is_mention_all(
            {"slots": {"action": "mention_all", "message": "送诗",
                       "content_need": "creative"}},
            "下班了 每个人送一首诗给他们"))
        self.assertFalse(reply_bot._is_mention_all(
            {"slots": {"action": "mention_all",
                       "message": "送给大家一首歌：《僵住了》"}},
            "送给群里所有人一首歌叫僵住了"))
        self.assertTrue(reply_bot._is_mention_all(
            {"slots": {"action": "mention_all", "message": "新年快乐"}},
            "@智能小助手2 艾特全群发新年快乐"))

    def test_non_broadcast_gift_normalized_from_mention_all(self) -> None:
        """t9d90a0e3：『送给群里所有人一首歌』不得挂起成 @全体成员广播。"""
        from app.intent import agent_intent

        out = agent_intent._normalize_intent_result(
            {"intent": "action", "capability": "action",
             "slots": {"action": "mention_all", "message": "送给大家一首歌：《僵住了》"},
             "answer_shape": "action", "confidence": 0.72},
            {"intent": "general", "slots": {}},
            "送给群里所有人一首歌叫僵住了", "")
        self.assertEqual(out["intent"], "general")
        self.assertEqual(out.get("capability"), "general")
        self.assertNotIn("action", out.get("slots") or {})
        self.assertEqual(out.get("answer_shape"), "text")

    def test_confidence_caps_content_without_plan(self) -> None:
        """P4 黄金：声明了内容取证需求却无工具步骤，置信度不得落在 high。"""
        out = calibrate({"intent": "chitchat", "source": "llm", "confidence": 0.95,
                         "evidence": [{"quote": "根据今天的观察", "supports": "观察"}],
                         "slots": {"content_need": "summary"}, "plan": []})
        self.assertLess(out["score"], 0.85, out)
        self.assertIn("content_evidence_without_plan", out["reasons"])

    def test_intent_timeout_budget(self) -> None:
        """P5 黄金：意图阶段配置短预算与重试次数，避免 15s 超时直接弃权。"""
        self.assertLessEqual(reply_bot.INTENT_RETRY_BUDGET, 2)
        self.assertLess(reply_bot.INTENT_WARM_MIN_QUIET, 1e9)


if __name__ == "__main__":
    unittest.main()
