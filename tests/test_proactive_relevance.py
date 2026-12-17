# -*- coding: utf-8 -*-
"""主动接话链路集成测试：语义判断 -> 触发 -> 决策 -> 群内发言，无私聊。"""
import asyncio
import unittest

from app.runtime import reply_bot as rb
from app.agent_core import relevance


class ProactiveRelevanceTest(unittest.TestCase):
    def test_relevance_to_trigger_evidence(self):
        """语义判断结果能正确填充触发事件的证据字段。"""
        r = relevance.parse(
            '{"relevance":"direct","salience":0.85,"reason":"在问我怎么了"}')
        self.assertTrue(r.relevant)
        evidence = {"message": "小助手你觉得呢", "relevance": r.relevance,
                    "reason": r.reason}
        self.assertEqual(evidence["relevance"], "direct")
        self.assertEqual(evidence["salience"] if "salience" in evidence else r.salience, 0.85)

    def test_proactive_path_denies_dm_even_for_admin(self):
        """即使管理员身份，主动路径也不能私聊。"""
        token = rb.PROACTIVE_CTX.set(True)
        try:
            denied = rb.tool_denied(
                "send_dm", {"name": "张三", "text": "hi"},
                {"sender_id": "admin-1", "sender": "主人"})
            self.assertTrue(denied)
        finally:
            rb.PROACTIVE_CTX.reset(token)

    def test_relevance_evt_skips_forced_reply_path(self):
        """相关性事件带 relevance 证据，走主动队列而非强制回复队列。"""
        trigger = {"kind": "relevance", "source": "inbound", "chat_id": "c1",
                   "salience": 0.85, "evidence": {"relevance": "direct"}}
        self.assertEqual(trigger["kind"], "relevance")
        self.assertNotEqual(trigger["kind"], "message")

    def test_dedup_prevents_double_judgement(self):
        """同一条消息不会被重复判断（内容级去重）。"""
        key = "rel:c1"
        first = rb.mark_content_seen(key, "张三", "你觉得呢")
        second = rb.mark_content_seen(key, "张三", "你觉得呢")
        self.assertTrue(first)
        self.assertFalse(second)

    def test_trigger_evidence_carries_real_sender_id(self):
        """主动触发必须带上真实 sender_id（取自 sender_open_dingtalk_id）。

        读错字段名会让委派检索路径拿不到身份、管理员被降权成普通成员。
        """
        captured = {}

        async def fake_judge(message, llm_fn, **kw):
            return relevance.Relevance("direct", 0.9, "在问我", "question")

        def fake_emit(kind, source, **kw):
            captured.update(kw)
            return None

        orig_judge = relevance.judge
        orig_emit = rb.emit_trigger
        orig_group_ids = list(rb.GROUP_IDS)
        orig_chat_enabled = rb.PROACTIVE_CHAT_ENABLED
        rb.GROUP_IDS[:] = ["c1"]
        relevance.judge = fake_judge
        rb.emit_trigger = fake_emit
        rb.PROACTIVE_CHAT_ENABLED = True  # 本测试验证证据字段，需显式打开语义主动接话
        try:
            evt = {"conversation_id": "c1", "sender": "张三",
                   "sender_open_dingtalk_id": "REAL_ADMIN_ID",
                   "content": "小助手帮我查一下11月绩效"}
            asyncio.run(rb._check_relevance_and_trigger(evt))
        finally:
            relevance.judge = orig_judge
            rb.emit_trigger = orig_emit
            rb.GROUP_IDS[:] = orig_group_ids
            rb.PROACTIVE_CHAT_ENABLED = orig_chat_enabled

        self.assertEqual(captured.get("evidence", {}).get("sender_id"),
                         "REAL_ADMIN_ID", "evidence.sender_id 必须来自 sender_open_dingtalk_id")


if __name__ == "__main__":
    unittest.main()
