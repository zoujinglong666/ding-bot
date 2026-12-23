# -*- coding: utf-8 -*-
"""上下文接续：引用原文必须进问题、但不得当成本轮诉求。

三类失效（2026-12-15 私聊实测）：
1. 私聊入口只取 content，引用原文被丢弃 → 模型看不到「这条/上面那条」指什么；
2. 引用原文被 `_fallback_sub_questions` / `_clauses_after` 按「以及/并且/还有」切分，
   引用别人的长消息被答成「这条消息里有 3 个子问题」；
3. 意图层判 need_clarify 却没给兜底问句，主链直接落到快路径，被构建日志抢答。
"""
import re
import unittest
from unittest.mock import patch

from app.intent import agent_intent
from app.runtime import dm_entry
from app.runtime import reply_bot
from app.agent_core.fast_path import model_allows_fast_path
from app.agent_core.intent_layer import resolve_intent_decision


class DmQuoteCarryTest(unittest.TestCase):
    """私聊：引用原文必须进入 question，与群聊同一口径。"""

    def test_dm_quote_reaches_question(self):
        dm_entry.clear()
        dm_entry.register("cid-dm-quote", "oid-admin")
        evt = {
            "type": "user_im_message_receive_o2o_all",
            "content": "/这条什么意思",
            "sender": "邹京龙",
            "sender_open_dingtalk_id": "oid-admin",
            "conversation_id": "cid-dm-quote",
            "message_id": "mid-dm-quote-1",
            "quoted_message": {"content": "明天上线前把接口文档补齐", "sender": "陈潘"},
        }
        enqueued = []
        try:
            with patch.object(reply_bot, "ADMIN_IDS", ["oid-admin"]), \
                    patch.object(reply_bot, "OWNER_IDS", []), \
                    patch.object(reply_bot, "enqueue_event",
                                 lambda _queue, item: enqueued.append(item)):
                reply_bot._handle_direct_stream_event(evt, None)
        finally:
            dm_entry.clear()
        self.assertEqual(len(enqueued), 1, "私聊引用消息没进队列")
        question = enqueued[0][1]
        self.assertIn("接口文档补齐", question, "私聊丢了引用原文")
        self.assertIn("这条什么意思", question)


class QuoteNotRequestTest(unittest.TestCase):
    """引用原文只是上下文：不能参与诉求切分与剩余子句提取。"""

    QUOTED = ("[引用@陈潘] 需求评审还有提测以及上线都要在周五之前完成\n"
              "帮我查一下今天谁发言最多")

    def test_quote_not_split_into_sub_questions(self):
        subs = agent_intent._fallback_sub_questions(self.QUOTED)
        self.assertEqual(len(subs), 1, f"引用被切成子问题: {subs}")
        self.assertIn("谁发言最多", subs[0]["text"])

    def test_model_subquestions_from_quote_dropped(self):
        raw = [{"text": "需求评审"}, {"text": "提测"}, {"text": "上线"}]
        subs = agent_intent._normalize_sub_questions(raw, self.QUOTED)
        self.assertEqual([s["text"] for s in subs], ["帮我查一下今天谁发言最多"])

    def test_clauses_after_ignores_quote(self):
        rest = agent_intent._clauses_after(
            "[引用@陈潘] 谁没说话，另外把绩效文档找出来\n今天谁发言最多",
            re.compile("谁发言最多"))
        self.assertEqual(rest, "", f"引用里的诉求被当成剩余子句: {rest}")

    def test_ask_text_skips_quote(self):
        self.assertEqual(agent_intent._ask_text(self.QUOTED), "帮我查一下今天谁发言最多")


class ClarifyBeforeFastPathTest(unittest.TestCase):
    """要澄清的决策必须先有问句，且任何快路径不得抢答。"""

    def test_need_clarify_gets_default_question(self):
        decision = resolve_intent_decision("确认", {
            "intent": "general", "raw_intent": "general", "confidence": 0.3,
            "need_clarify": True, "clarify_question": "", "source": "llm"})
        self.assertTrue(decision.need_clarify)
        self.assertTrue(decision.clarify_question.strip(),
                        "need_clarify 没有兜底问句，主链会继续往下走")

    def test_fast_path_denied_when_clarify_pending(self):
        intent = {"source": "llm", "intent": "general", "need_clarify": True}
        self.assertFalse(model_allows_fast_path("pipeline_log", intent, "unknown", "确认"))

    def test_fast_path_denied_when_abstained(self):
        intent = {"source": "llm", "intent": "general", "abstain_kind": "unrecognized"}
        self.assertFalse(model_allows_fast_path("pipeline_log", intent, "unknown", "确认"))

    def test_actionable_decision_still_allows_fast_path(self):
        # 澄清已被字面可执行推翻时，正常快路径不受影响
        # 2026-12-23：意图由 general 改成 build —— 模型对构建类问题的真实意图实测
        # 就是 build（日志/排障/状态/触发命令/Jenkins 链接 11/11 全给 build），
        # general 表示模型没认出构建问题（定义型问题就落在这里），此时按 I5
        # 不许用确定性快路径抢答。
        intent = {"source": "llm", "intent": "build", "need_clarify": False}
        self.assertTrue(model_allows_fast_path("pipeline_log", intent, "unknown", "看下构建日志"))

    def test_unrecognized_domain_does_not_hit_build_log(self):
        # 模型没认出构建问题 → 确定性日志快路径不许抢答（I5）：
        # 「jenkins 是什么」原本会被抢答成一段控制台日志（示例相似度 0.688 ≥ 阈值）。
        intent = {"source": "llm", "intent": "general", "need_clarify": False}
        self.assertFalse(model_allows_fast_path(
            "pipeline_log", intent, "unknown", "jenkins 是什么"))


class BuildLogQuestionBoundaryTest(unittest.TestCase):
    """构建日志问法必须够具体：短应答句不能被判成「看构建日志」。"""

    def test_acknowledgements_are_not_build_log_questions(self):
        from app.agent_core import fast_path_guards

        for q in ("确认", "执行", "确定", "收到", "好的"):
            self.assertFalse(fast_path_guards.is_log_question(q), q)

    def test_real_log_questions_still_hit(self):
        from app.agent_core import fast_path_guards

        for q in ("看下构建日志", "昨天那次构建怎么挂的", "帮我看下 jenkins 控制台"):
            self.assertTrue(fast_path_guards.is_log_question(q), q)


if __name__ == "__main__":
    unittest.main()
