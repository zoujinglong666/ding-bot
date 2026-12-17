# -*- coding: utf-8 -*-
"""语义相关性判断与实时接话模式测试。"""
import asyncio
import unittest

from app.agent_core import relevance
from app.agent_core import speak_gate as sg


class RelevanceTest(unittest.TestCase):
    def test_parse_direct(self):
        r = relevance.parse(
            '{"relevance":"direct","salience":0.9,"reason":"在问我怎么了"}')
        self.assertTrue(r.relevant)
        self.assertEqual(r.relevance, relevance.DIRECT)
        self.assertAlmostEqual(r.salience, 0.9)

    def test_parse_about(self):
        r = relevance.parse(
            '{"relevance":"about","salience":0.6,"reason":"在评价机器人"}')
        self.assertTrue(r.relevant)

    def test_parse_none_forces_zero_salience(self):
        r = relevance.parse(
            '{"relevance":"none","salience":0.95,"reason":"闲聊"}')
        self.assertFalse(r.relevant)
        self.assertEqual(r.salience, 0.0)

    def test_parse_bad_output_fail_closed(self):
        for bad in ("not json", "[]", "{}", '{"relevance":"weird"}'):
            r = relevance.parse(bad)
            self.assertFalse(r.relevant, bad)

    def test_salience_clamped_and_reason_truncated(self):
        r = relevance.parse(
            '{"relevance":"direct","salience":5,"reason":"' + "x" * 300 + '"}')
        self.assertAlmostEqual(r.salience, 1.0)
        self.assertLessEqual(len(r.reason), 160)

    def test_judge_exception_is_none(self):
        async def boom(prompt):
            raise RuntimeError("model down")
        r = asyncio.run(relevance.judge("你好", boom))
        self.assertFalse(r.relevant)

    def test_prompt_has_no_regex_hint(self):
        prompt = relevance.build_prompt("你刚说的那个", "上下文", "智能小助手")
        self.assertIn("待判断消息", prompt)
        self.assertIn("智能小助手", prompt)

    def test_signal_parsed(self):
        """成本模型依赖的结构化 signal 必须能从模型输出解析出来。"""
        cases = {
            "insult": relevance.SIG_INSULT,
            "question": relevance.SIG_QUESTION,
            "ack": relevance.SIG_ACK,
            "praise": relevance.SIG_PRAISE,
            "neutral": relevance.SIG_NEUTRAL,
        }
        for raw, expected in cases.items():
            r = relevance.parse(
                f'{{"relevance":"direct","signal":"{raw}",'
                f'"salience":0.8,"reason":"x"}}')
            self.assertEqual(r.signal, expected, raw)

    def test_signal_markdown_fence(self):
        r = relevance.parse(
            '```json\n{"relevance":"direct","signal":"insult",'
            '"salience":0.9,"reason":"骂我"}\n```')
        self.assertEqual(r.signal, relevance.SIG_INSULT)

    def test_signal_bad_and_missing_fallback_neutral(self):
        r = relevance.parse('{"relevance":"direct","signal":"weird","salience":0.8}')
        self.assertEqual(r.signal, relevance.SIG_NEUTRAL)
        r = relevance.parse('{"relevance":"direct","salience":0.8}')
        self.assertEqual(r.signal, relevance.SIG_NEUTRAL, "缺省 signal 应为 neutral")

    def test_prompt_requires_signal(self):
        prompt = relevance.build_prompt("你刚说的那个")
        self.assertIn("signal", prompt)
        for sig in ("insult", "question", "ack", "praise", "neutral"):
            self.assertIn(sig, prompt)


class ConversationalGateTest(unittest.TestCase):
    def setUp(self):
        self.orig = (sg.DAILY_CAP, sg.COOLDOWN_SEC, sg.DEDUP_WINDOW_SEC,
                     sg.MIN_SALIENCE)
        sg.DAILY_CAP, sg.COOLDOWN_SEC = 1, 99999
        sg.DEDUP_WINDOW_SEC, sg.MIN_SALIENCE = 600, 0.4

    def tearDown(self):
        (sg.DAILY_CAP, sg.COOLDOWN_SEC, sg.DEDUP_WINDOW_SEC,
         sg.MIN_SALIENCE) = self.orig

    def test_conversational_skips_cap_and_cooldown(self):
        import os
        import tempfile
        orig = os.environ.get("SPEAK_GATE_DB")
        h = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h.close()
        os.environ["SPEAK_GATE_DB"] = h.name
        sg._INITIALIZED.discard(h.name)
        try:
            async def yes(prompt):
                return '{"speak": true, "reason": "接话"}'

            ctx1 = sg.GateContext(chat_id="c1", work_hours=True,
                                  salience=0.9, conversational=True)
            ctx2 = sg.GateContext(chat_id="c1", work_hours=True,
                                  salience=0.9, conversational=True)
            t1 = {"kind": "relevance", "chat_id": "c1",
                  "evidence": {"trace_id": "a"}, "salience": 0.9}
            t2 = {"kind": "relevance", "chat_id": "c1",
                  "evidence": {"trace_id": "b"}, "salience": 0.9}
            d1 = asyncio.run(sg.decide(t1, ctx1, llm_fn=yes))
            d2 = asyncio.run(sg.decide(t2, ctx2, llm_fn=yes))
            self.assertTrue(d1.speak)
            self.assertTrue(d2.speak, "实时接话不应被冷却/日限拦住")
        finally:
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
