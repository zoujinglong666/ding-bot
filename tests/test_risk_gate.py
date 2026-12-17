# -*- coding: utf-8 -*-
"""PRISM 风险模型测试：场景成本、阈值、不确定性与 deliberation。"""
import asyncio
import os
import tempfile
import unittest

from app.agent_core import speak_gate as sg


class RiskGateBase(unittest.TestCase):
    """隔离数据库；用 NamedTemporaryFile 避免 Windows 目录清理的文件锁。"""
    def setUp(self):
        self.orig_db = os.environ.get("SPEAK_GATE_DB")
        h = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h.close()
        self.tmp_db = h.name
        os.environ["SPEAK_GATE_DB"] = self.tmp_db
        sg._INITIALIZED.discard(self.tmp_db)

    def tearDown(self):
        if self.orig_db is None:
            os.environ.pop("SPEAK_GATE_DB", None)
        else:
            os.environ["SPEAK_GATE_DB"] = self.orig_db
        try:
            os.unlink(self.tmp_db)
        except OSError:
            pass

    def decide(self, trigger, llm):
        ctx = sg.GateContext(chat_id="c1", work_hours=True,
                             salience=float(trigger.get("salience") or 0.9),
                             conversational=True)
        return asyncio.run(sg.decide(trigger, ctx, llm_fn=llm))


class RiskModelTest(RiskGateBase):
    def test_scenario_classification(self):
        self.assertEqual(sg.classify_scenario(
            {"kind": "relevance", "evidence": {"relevance": "direct"}}), sg.SC_DIRECT)
        self.assertEqual(sg.classify_scenario(
            {"kind": "relevance", "evidence": {"relevance": "about"}}), sg.SC_ABOUT)
        self.assertEqual(sg.classify_scenario({"kind": "clock"}), sg.SC_CLOCK)
        self.assertEqual(sg.classify_scenario({"kind": "reminder"}), sg.SC_REMINDER)

    def test_costs_are_asymmetric(self):
        """被直接骂的漏报成本必须远高于定时播报。"""
        direct = sg.cost_for(sg.SC_DIRECT)
        clock = sg.cost_for(sg.SC_CLOCK)
        self.assertGreater(direct.fn, direct.fp, "direct 漏报应比误报贵")
        self.assertGreater(clock.fp, clock.fn, "clock 误报应比漏报贵")
        self.assertLess(direct.threshold, clock.threshold,
                        "被点名的发言阈值必须低于定时播报")

    def test_threshold_formula(self):
        c = sg.ScenarioCost(fp=3.0, fn=1.0)
        self.assertAlmostEqual(c.threshold, 0.75)

    def test_low_q_speak_for_direct(self):
        """direct 场景 q=0.3 就该发言（阈值 0.091）；clock 则沉默。"""
        self.assertGreater(0.3, sg.risk_threshold(sg.SC_DIRECT))
        self.assertLess(0.3, sg.risk_threshold(sg.SC_CLOCK))

    def test_parse_verdict_q_and_u(self):
        q, u, reason, affect = sg._parse_verdict(
            '{"probability":0.72,"uncertainty":0.2,"reason":"在问我",'
            '"affect":{"valence":0.1}}')
        self.assertAlmostEqual(q, 0.72)
        self.assertAlmostEqual(u, 0.2)
        self.assertEqual(affect, {"valence": 0.1})

    def test_parse_verdict_markdown_fence(self):
        """模型常把 JSON 包在 ```json code fence 里，必须能解析。"""
        q, u, reason, _ = sg._parse_verdict(
            '```json\n{"probability":0.2,"uncertainty":0.1,"reason":"旁观"}\n```')
        self.assertAlmostEqual(q, 0.2)
        self.assertAlmostEqual(u, 0.1)

    def test_parse_verdict_clamps_and_legacy(self):
        q, u, _, _ = sg._parse_verdict(
            '{"probability":5,"uncertainty":-1,"reason":"x"}')
        self.assertEqual(q, 1.0)
        self.assertEqual(u, 0.0)
        q, u, _, _ = sg._parse_verdict('{"speak":true,"reason":"旧格式"}')
        self.assertEqual(q, 0.9)
        self.assertEqual(u, 0.0)

    def test_deliberation_triggered_near_threshold(self):
        """q 接近阈值必须触发二次复核。about 阈值 0.75，给 q=0.7 属边界。"""
        calls = []

        async def llm(prompt):
            calls.append(prompt)
            if "复核器" in prompt:
                return '{"probability":0.1,"uncertainty":0.2,"reason":"是闲聊"}'
            return '{"probability":0.7,"uncertainty":0.2,"reason":"拿不准"}'

        t = {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
             "evidence": {"relevance": "about", "message": "机器人挺逗"}}
        d = self.decide(t, llm)
        self.assertTrue(d.deliberated, "边界判断应触发复核")
        self.assertGreaterEqual(len(calls), 2, "应调用两次模型")
        self.assertEqual(d.action, sg.SUPPRESS)

    def test_high_uncertainty_triggers_deliberation(self):
        calls = []

        async def llm(prompt):
            calls.append(prompt)
            if "复核器" in prompt:
                return '{"probability":0.9,"uncertainty":0.1,"reason":"确实是骂我"}'
            return '{"probability":0.85,"uncertainty":0.8,"reason":"好像在骂我"}'

        t = {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
             "evidence": {"relevance": "direct", "message": "傻逼"}}
        d = self.decide(t, llm)
        self.assertTrue(d.deliberated, "高不确定性应触发复核")
        self.assertEqual(d.action, sg.SPEAK, "复核确认后应发言")
        self.assertGreater(d.final_probability, d.threshold)

    def test_decision_audit_has_risk_fields(self):
        async def llm(prompt):
            return '{"probability":0.95,"uncertainty":0.1,"reason":"点名"}'

        t = {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
             "evidence": {"relevance": "direct", "message": "你怎么不说话"}}
        d = self.decide(t, llm)
        self.assertEqual(d.scenario, sg.SC_DIRECT)
        # 上下文模型生效：directness=1 抬高 FN，阈值应不高于裸场景基线
        self.assertLessEqual(d.threshold, sg.risk_threshold(sg.SC_DIRECT))
        self.assertGreaterEqual(d.cost_fn, sg.cost_for(sg.SC_DIRECT).fn)
        rows = sg.recent_decisions(1, "c1")
        self.assertEqual(rows[0]["scenario"], sg.SC_DIRECT)
        self.assertAlmostEqual(rows[0]["probability"], 0.95)

    def test_clock_needs_high_q(self):
        """定时播报阈值高：q=0.5 不够，q=0.9 才发言。"""
        async def llm(prompt):
            return '{"probability":0.5,"uncertainty":0.1,"reason":"一般"}'
        t = {"kind": "clock", "chat_id": "c1", "salience": 0.5,
             "evidence": {"task": "喝水提醒"}}
        ctx = sg.GateContext(chat_id="c1", work_hours=True, salience=0.5)
        d = asyncio.run(sg.decide(t, ctx, llm_fn=llm))
        self.assertEqual(d.action, sg.SUPPRESS, "q=0.5 低于 clock 阈值 0.75")

    def test_signal_changes_cost(self):
        """被骂 vs 中性：FP 更低、FN 更高 → 阈值更低（更愿意回）。"""
        neutral = sg.cost_for(sg.SC_DIRECT, "neutral")
        insult = sg.cost_for(sg.SC_DIRECT, "insult")
        self.assertLess(insult.fp, neutral.fp)
        self.assertGreater(insult.fn, neutral.fn)
        self.assertLess(insult.threshold, neutral.threshold)

    def test_context_raises_fp_and_fn(self):
        """上下文因子：热闹/刚发言/非高峰抬 FP；亲近/直接/漏回抬 FN。"""
        base = sg.cost_with_context(sg.SC_ABOUT, "neutral")
        noisy = sg.cost_with_context(sg.SC_ABOUT, "neutral", sg.CostContext(
            group_activity=1.0, recent_speak=1.0, off_hours=1.0))
        self.assertGreater(noisy.fp, base.fp)
        self.assertAlmostEqual(noisy.fn, base.fn)
        caring = sg.cost_with_context(sg.SC_ABOUT, "neutral", sg.CostContext(
            affection=1.0, directness=1.0, unanswered=1.0))
        self.assertGreater(caring.fn, base.fn)
        self.assertAlmostEqual(caring.fp, base.fp)

    def test_decision_uses_signal_and_records_it(self):
        async def llm(prompt):
            return '{"probability":0.3,"uncertainty":0.1,"reason":"在骂我"}'
        t = {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
             "evidence": {"relevance": "direct", "signal": "insult", "message": "傻逼"}}
        d = self.decide(t, llm)
        # insult 阈值应低于 direct/neutral 的默认阈值
        self.assertLess(d.threshold, sg.risk_threshold(sg.SC_DIRECT, "neutral"))
        rows = sg.recent_decisions(1, "c1")
        self.assertEqual(rows[0]["signal"], "insult")

    def test_learned_multipliers_raise_cost(self):
        """隔离 feedback DB，灌入误报样本，验证决策 FP 成本上移。"""
        import time
        from app.agent_core import feedback as fb
        orig_fb = os.environ.get("FEEDBACK_DB")
        fh = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        fh.close()
        os.environ["FEEDBACK_DB"] = fh.name
        fb._INITIALIZED.discard(fh.name)
        try:
            now = time.time()
            for i in range(3):
                fb.record(i, "speak", feedback=fb.NEGATIVE,
                          scenario="direct", signal="insult", now=now)
            async def llm(prompt):
                return '{"probability":0.5,"uncertainty":0.1,"reason":""}'
            t = {"kind": "relevance", "chat_id": "c1", "salience": 0.9,
                 "evidence": {"relevance": "direct", "signal": "insult", "message": "你烦不烦"}}
            d = self.decide(t, llm)
            base = sg.cost_for(sg.SC_DIRECT, "insult")
            self.assertGreater(d.cost_fp, base.fp, "学习到误报后 FP 成本应上升")
        finally:
            if orig_fb is None:
                os.environ.pop("FEEDBACK_DB", None)
            else:
                os.environ["FEEDBACK_DB"] = orig_fb
            fb._INITIALIZED.discard(fh.name)
            try:
                os.unlink(fh.name)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
