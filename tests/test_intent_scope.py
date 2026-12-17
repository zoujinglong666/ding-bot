# -*- coding: utf-8 -*-
"""回归：意图层范围判定（scope）。

P26：「我的部门有多少人」被 self 规则抢先，判成 scope=self，
进而用查本人档案的工具去回答部门人数。黄金集见 evals/dataset.py::SCOPE_CASES。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.intent_layer import _infer_scope, resolve_intent_decision  # noqa: E402
from evals.dataset import SCOPE_CASES  # noqa: E402


class TestIntentScope(unittest.TestCase):
    def test_scope_golden_cases(self) -> None:
        for case in SCOPE_CASES:
            with self.subTest(q=case["q"]):
                got = _infer_scope(case["q"], case.get("intent", ""),
                                   case.get("model_scope", ""), "")
                self.assertEqual(got, case["scope"], case.get("note", ""))

    def test_my_dept_not_person(self) -> None:
        # 核心回归：即使模型给 scope=self，也要被原文的「部门」纠正
        d = resolve_intent_decision(
            "我的部门有多少人",
            {"intent": "dept_members", "scope": "self", "confidence": 0.9},
        )
        self.assertEqual(d.scope, "dept")
        self.assertEqual(d.intent, "dept_members")
        # 原文明确范围后，模型自由文本 scope 只是噪声：纠偏但不再挂冲突。
        self.assertFalse(any("scope" in c for c in d.conflicts))

    def test_self_attribute_still_self(self) -> None:
        d = resolve_intent_decision(
            "我的工号是多少",
            {"intent": "self_attribute", "confidence": 0.9},
        )
        self.assertEqual(d.scope, "self")
        self.assertEqual(d.intent, "self_attribute")

    def test_bare_wo_not_self(self) -> None:
        # 裸「我」不指向本人：我们公司有多少人 -> org（intent 兜底）
        got = _infer_scope("我们公司有多少人", "whole_org", "", "")
        self.assertEqual(got, "org")


if __name__ == "__main__":
    unittest.main()
