# -*- coding: utf-8 -*-
"""六阶段裁决回归：Decision 契约、准入/计划/降级纯函数、主链瘦身守卫。

这些用例保护的是架构边界，不是某条话术：
- 阶段只返回 Decision，发送仍只有 compose_turn 一个出口；
- 快路径顺序/准入只在 pipeline.plan 裁决，handler 不再各自判断；
- 模型异常话术只在 pipeline.degrade 裁决（I3）。
"""
from __future__ import annotations

import ast
import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
import app.agent_core.pipeline.degrade as degrade  # noqa: E402
from app.agent_core.pipeline import admission, decision, plan  # noqa: E402


class TestDecisionContract(unittest.TestCase):
    def test_constructors(self) -> None:
        self.assertEqual(decision.proceed().action, decision.CONTINUE)
        self.assertFalse(decision.proceed().done)
        self.assertEqual(decision.stop("x").action, decision.STOP)
        self.assertEqual(decision.stop("x").reason, "x")
        sent = decision.reply("答案", "TAG")
        self.assertEqual((sent.action, sent.answer, sent.tag),
                         (decision.REPLY, "答案", "TAG"))
        self.assertTrue(sent.done)
        bad = decision.degrade("降级", "429")
        self.assertEqual((bad.action, bad.answer, bad.reason),
                         (decision.DEGRADE, "降级", "429"))

    def test_answer_is_always_text(self) -> None:
        self.assertEqual(decision.reply(None).answer, "")
        self.assertEqual(decision.reply(123).answer, "123")


class TestAdmission(unittest.TestCase):
    def decide(self, **overrides):
        kwargs = dict(is_dm=False, group_allowed=True, dm_self_check=False,
                      raw_text="我们部门有哪些人", media_only=False, name="张三")
        kwargs.update(overrides)
        return admission.decide_inbound(**kwargs)

    def test_group_denied_stops_silently(self) -> None:
        out = self.decide(is_dm=False, group_allowed=False)
        self.assertEqual(out.action, decision.STOP)
        self.assertEqual(out.reason, admission.GROUP_DENIED)

    def test_dm_self_check_replies_without_model(self) -> None:
        out = self.decide(is_dm=True, dm_self_check=True)
        self.assertEqual(out.action, decision.REPLY)
        self.assertEqual(out.tag, "DM-PING")
        self.assertIn("张三", out.answer)

    def test_dm_empty_text_gets_usage(self) -> None:
        out = self.decide(is_dm=True, raw_text="")
        self.assertEqual(out.action, decision.REPLY)
        self.assertEqual(out.tag, "DM-USAGE")

    def test_dm_media_only_continues(self) -> None:
        out = self.decide(is_dm=True, raw_text="", media_only=True)
        self.assertEqual(out.action, decision.CONTINUE)

    def test_normal_question_continues(self) -> None:
        self.assertEqual(self.decide().action, decision.CONTINUE)


class TestPlanEligibility(unittest.TestCase):
    """快路径准入：门禁同时裁决「来源/意图/范围」与「这条快路径的执行条件」。

    P3 起门禁还带 guard（app.agent_core.fast_path_guards）：统计类快路径需要
    结构化槽位，构建类快路径需要明确的构建命令。因此用例里的意图决策
    带上真实链路里本来就有的 slots。
    """

    def test_trusted_intent_allows_declared_fast_path(self) -> None:
        intent = {"intent": "redpacket", "source": "llm", "slots": {"time": "今天"}}
        names = plan.eligible_fast_paths(intent, "group", "谁发过红包")
        self.assertIn("redpacket", names)

    def test_untrusted_source_denies_without_pattern(self) -> None:
        intent = {"intent": "redpacket", "source": "rule-fallback",
                  "slots": {"time": "今天"}}
        names = plan.eligible_fast_paths(intent, "group", "今天天气不错")
        self.assertNotIn("redpacket", names)

    def test_untrusted_source_allowed_by_pattern(self) -> None:
        intent = {"intent": "redpacket", "source": "rule-fallback",
                  "slots": {"time": "今天"}}
        names = plan.eligible_fast_paths(intent, "group", "谁发过红包")
        self.assertIn("redpacket", names)

    def test_missing_slots_blocks_statistic_fast_path(self) -> None:
        """没有时间槽位就不猜口径（门禁裁决，handler 不再自己判）。"""
        intent = {"intent": "redpacket", "source": "llm", "slots": {}}
        names = plan.eligible_fast_paths(intent, "group", "谁发过红包")
        self.assertNotIn("redpacket", names)

    def test_unspoken_is_disabled(self) -> None:
        intent = {"intent": "unspoken", "source": "llm", "slots": {"time": "今天"}}
        self.assertNotIn("unspoken", plan.eligible_fast_paths(intent, "group", "谁没发言"))

    def test_order_is_stable(self) -> None:
        intent = {"intent": "general", "source": "rule-fallback", "slots": {}}
        names = plan.eligible_fast_paths(intent, "org", "帮我构建一下")
        self.assertIn("build", names)
        self.assertEqual(list(names), [n for n in plan.FAST_PATH_ORDER if n in names])

    def test_missing_decision_denies_everything(self) -> None:
        self.assertEqual(plan.eligible_fast_paths(None, "group", "谁发过红包"), ())


class TestDegrade(unittest.TestCase):
    def test_rate_limit(self) -> None:
        out = degrade.decide_failure(Exception("429 rate limit"))
        self.assertEqual(out.action, decision.DEGRADE)
        self.assertEqual(out.answer, degrade.RATE_LIMIT_ANSWER)
        self.assertEqual(out.reason, "rate_limit")

    def test_timeout_is_model_error(self) -> None:
        out = degrade.decide_failure(TimeoutError("timed out"))
        self.assertEqual(out.action, decision.DEGRADE)
        self.assertIn("模型服务这次异常", out.answer)
        self.assertIn("超时", out.answer)

    def test_unknown_error_uses_generic_answer(self) -> None:
        out = degrade.decide_failure(RuntimeError("boom"))
        self.assertEqual(out.answer, degrade.GENERIC_ANSWER)

    def test_classify_failure_is_text_view(self) -> None:
        exc = RuntimeError("boom")
        self.assertEqual(degrade.classify_failure(exc),
                         degrade.decide_failure(exc).answer)

    def test_reply_bot_reexports_same_templates(self) -> None:
        self.assertIs(reply_bot.MODEL_ERROR_ANSWER, degrade.MODEL_ERROR_ANSWER)
        self.assertIs(reply_bot.RATE_LIMIT_ANSWER, degrade.RATE_LIMIT_ANSWER)


class TestStageBoundary(unittest.TestCase):
    def test_main_chain_is_thin(self) -> None:
        node = ast.parse(Path(reply_bot.__file__).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(node)
                  if isinstance(n, ast.AsyncFunctionDef) and n.name == "_handle_event_impl")
        ifs = sum(1 for n in ast.walk(fn) if isinstance(n, ast.If))
        lines = fn.end_lineno - fn.lineno + 1
        self.assertLessEqual(ifs, 5, f"主链又有 {ifs} 个 if，判断应下沉到阶段")
        self.assertLessEqual(lines, 45, f"主链 {lines} 行，应只做取事件→走阶段→发结果")

    def test_six_stages_exist_and_are_coroutines(self) -> None:
        for name in ("_stage_admission", "_stage_intent", "_stage_plan",
                     "_stage_coverage", "_stage_compose"):
            fn = getattr(reply_bot, name, None)
            self.assertTrue(inspect.iscoroutinefunction(fn), name)
        # 降级是纯函数，由计划阶段调用。
        self.assertTrue(callable(degrade.classify_failure))

    def test_main_chain_calls_every_stage(self) -> None:
        source = inspect.getsource(reply_bot._handle_event_impl)
        for name in ("_stage_admission", "_stage_intent", "_stage_plan",
                     "_stage_coverage", "_stage_compose"):
            self.assertIn(name, source)

    def test_main_chain_sends_both_reply_and_degrade(self) -> None:
        """I3：降级裁决必须同样落地发送，不能因为 action 不同被静默丢掉。"""
        source = inspect.getsource(reply_bot._handle_event_impl)
        self.assertIn("REPLY, DEGRADE", source)
        self.assertIn("ctx.reply(", source)

    def test_pipeline_modules_do_not_send_or_import_reply_bot(self) -> None:
        import re

        for module in (admission, decision, degrade, plan):
            src = Path(module.__file__).read_text(encoding="utf-8")
            # 只禁止「导入 reply_bot / 直调发送」，docstring 里提到阶段名不算耦合。
            self.assertIsNone(
                re.search(r"^(?:import|from)\s+(?:app\.runtime\.)?reply_bot\b", src, re.M),
                module.__name__)
            self.assertIsNone(
                re.search(r"^from\s+app\.runtime\s+import\s+reply_bot\b", src, re.M),
                module.__name__)
            self.assertNotIn("send_reply(", src, module.__name__)
            self.assertNotIn("compose_turn(", src, module.__name__)


if __name__ == "__main__":
    unittest.main()
