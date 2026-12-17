# -*- coding: utf-8 -*-
"""归属守卫：覆盖判定只在 coverage，模型失败话术只在 pipeline.degrade。

这两个「唯一归属点」是 P2 收尾的核心：
- `render.ensure_answer_complete` 只消费 `coverage` 的缺口判定，不再自带第二套判断；
- 429 / 超时 / 连接中断的对外话术只在 `pipeline.degrade` 拼接，
  `reply_bot` 的分支只决定「要不要说」，不决定「怎么说」。

用例只看结构与入口，不看某句话术是否好听——话术调整不应该让守卫失败，
但「多出一份判断」必须失败。
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core.delivery import coverage, render  # noqa: E402
import agent_core.pipeline.degrade as degrade  # noqa: E402


class TestCoverageSingleEntry(unittest.TestCase):
    """I2：缺口判定只有 coverage 一个入口。"""

    def test_render_drops_legacy_fallback_sub_questions(self) -> None:
        sig = inspect.signature(render.ensure_answer_complete)
        self.assertNotIn("fallback_sub_questions", sig.parameters,
                         "render 仍在接收遗留的子问题兜底参数，说明判定还没收敛")

    def test_render_does_not_call_verify_primitive_directly(self) -> None:
        src = textwrap.dedent(inspect.getsource(render.ensure_answer_complete))
        called = {node.func.id for node in ast.walk(ast.parse(src))
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertNotIn(
            "verify_task_completion", called,
            "render 又直接调用了覆盖判定原语，应与 coverage 同源")
        self.assertIn("resolve_gap_items", src)

    def test_gap_count_is_the_only_comparison_primitive(self) -> None:
        gaps = [{"text": "产品经理", "answer_type": "list"},
                {"text": "汇报线", "answer_type": "text"}]

        def verify(answer: str, items: list) -> list:
            return [g for g in items if g["text"] not in answer]

        self.assertEqual(coverage.gap_count("产品经理：黄尚勇", gaps, verify), 1)
        self.assertEqual(
            coverage.gap_count("产品经理：黄尚勇；汇报线：Carter", gaps, verify), 0)

    def test_retry_accepted_only_when_it_closes_more_gaps(self) -> None:
        subs = [{"text": "产品经理", "answer_type": "list"},
                {"text": "汇报线", "answer_type": "text"}]
        intent = {"intent": "role_members", "sub_questions": subs, "slots": {}}

        def verify(answer: str, gaps: list) -> list:
            return [g for g in gaps if g["text"] not in answer]

        async def handler(chat_id, sender, question, deadline, sender_id, slots=None):
            return "产品经理：黄尚勇；汇报线：Carter"

        out = asyncio.run(render.ensure_answer_complete(
            "cid", "张三", "产品经理的汇报线", "产品经理：黄尚勇",
            intent, verify, {"role_members": handler}))
        self.assertIn("汇报线：Carter", out)


class TestFailureTextSingleEntry(unittest.TestCase):
    """I3：模型失败的分类与话术只在 pipeline.degrade。"""

    def test_only_degrade_formats_the_model_error_template(self) -> None:
        offenders = []
        for path in [*sorted((ROOT / "app").rglob("*.py")),
                     *sorted((ROOT / "agent_core").rglob("*.py"))]:
            src = path.read_text(encoding="utf-8")
            if "MODEL_ERROR_ANSWER.format(" in src and path.name != "degrade.py":
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [],
                         "这些文件又自己拼接模型异常话术，应改调 pipeline.degrade")

    def test_templates_are_declared_only_in_degrade(self) -> None:
        src = (ROOT / "app/runtime/reply_bot.py").read_text(encoding="utf-8")
        self.assertNotIn("RATE_LIMIT_ANSWER = (", src)
        self.assertNotIn("MODEL_ERROR_ANSWER = (", src)
        self.assertNotIn("AI 开小差了", src)

    def test_error_text_matches_template(self) -> None:
        self.assertEqual(degrade.error_text("模型连接中断"),
                         degrade.MODEL_ERROR_ANSWER.format(reason="模型连接中断"))

    def test_failure_text_only_covers_model_failures(self) -> None:
        self.assertEqual(degrade.failure_text(ValueError("boom")), "")
        self.assertIn("超时", degrade.failure_text(TimeoutError("timed out")))

    def test_decide_failure_and_texts_agree_on_category(self) -> None:
        exc = TimeoutError("timed out")
        self.assertEqual(degrade.failure_text(exc), degrade.decide_failure(exc).answer)


if __name__ == "__main__":
    unittest.main()
