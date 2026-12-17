# -*- coding: utf-8 -*-
"""回归测试：不同内容的连续消息不能被去重键误合并。"""
import asyncio
import os
import tempfile
import unittest

from app.agent_core import speak_gate as sg


class DedupRegressionTest(unittest.TestCase):
    def test_different_relevance_messages_have_different_keys(self):
        a = sg.dedup_key("relevance", "c1", {
            "message": "小助手最近也不说话了", "relevance": "direct"})
        b = sg.dedup_key("relevance", "c1", {
            "message": "小助手你就是傻逼", "relevance": "direct"})
        self.assertNotEqual(a, b, "抱怨与辱骂必须生成不同去重键")

    def test_second_insult_not_suppressed_by_dedup(self):
        orig = os.environ.get("SPEAK_GATE_DB")
        h = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h.close()
        os.environ["SPEAK_GATE_DB"] = h.name
        sg._INITIALIZED.discard(h.name)
        orig_cooldown = sg.COOLDOWN_SEC
        sg.COOLDOWN_SEC = 0
        try:
            async def yes(prompt):
                return '{"speak": true, "reason": "接话"}'

            def trigger(msg):
                return {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
                        "evidence": {"message": msg, "relevance": "direct"}}

            ctx = sg.GateContext(chat_id="c1", work_hours=True,
                                 salience=0.9, conversational=True)
            d1 = asyncio.run(sg.decide(trigger("小助手最近也不说话了"), ctx, llm_fn=yes))
            d2 = asyncio.run(sg.decide(trigger("小助手你就是傻逼"), ctx, llm_fn=yes))
            self.assertTrue(d1.speak)
            self.assertTrue(d2.speak, "被骂必须能回应，不能被前一条的去重键挡住")
        finally:
            sg.COOLDOWN_SEC = orig_cooldown
            if orig is None:
                os.environ.pop("SPEAK_GATE_DB", None)
            else:
                os.environ["SPEAK_GATE_DB"] = orig
            try:
                os.unlink(h.name)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
