# -*- coding: utf-8 -*-
"""任务标注集回归：防止数量、切分、字段与脱敏约束被破坏。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.task_dataset import (CATEGORIES, EXPECTED_PER_CATEGORY,  # noqa: E402
                                EXPECTED_PER_SPLIT, load_cases,
                                load_raw, validate_dataset)


class TestTaskDataset(unittest.TestCase):
    def test_structure_passes_without_warning(self) -> None:
        data = load_raw()
        problems, warnings = validate_dataset(data)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [], "真实脱敏数据集不应再出现模板警告")
        self.assertIs((data.get("metadata") or {}).get("real"), True)

    def test_total_and_split(self) -> None:
        cases = load_cases()
        self.assertEqual(len(cases), 50)
        for category in CATEGORIES:
            subset = [c for c in cases if c["category"] == category]
            self.assertEqual(len(subset), EXPECTED_PER_CATEGORY)
            for split, expected in EXPECTED_PER_SPLIT.items():
                got = sum(1 for c in subset if c["split"] == split)
                self.assertEqual(got, expected, f"{category}/{split}")

    def test_single_turn_shape(self) -> None:
        for case in load_cases():
            turns = case["turns"]
            self.assertIsInstance(turns, list)
            self.assertTrue(turns)
            self.assertEqual(turns[0], case["q"])

    def test_validation_rejects_bad_sources_and_shapes(self) -> None:
        import copy
        raw = load_raw()

        def problems_after(mutate) -> list[str]:
            data = copy.deepcopy(raw)
            mutate(data)
            problems, _ = validate_dataset(data)
            return problems

        def set_field(idx: int, key: str, value) -> None:
            def f(data):
                data["cases"][idx][key] = value
            return f

        self.assertTrue(any("自引用" in p for p in problems_after(
            set_field(0, "source", "evals/task_cases.json#build-01"))))
        self.assertTrue(any("答案用例" in p for p in problems_after(
            set_field(0, "source", "evals/answer_cases.json#no_such_id"))))
        self.assertTrue(any("坑号" in p for p in problems_after(
            set_field(0, "source", "docs/PITFALLS.md 坑999"))))
        self.assertTrue(any("sub_questions" in p for p in problems_after(
            set_field(0, "sub_questions", "not-a-list"))))
        self.assertTrue(any("plan" in p for p in problems_after(
            set_field(0, "plan", [{"args": {}}]))))
        self.assertTrue(any("required_plan_steps" in p for p in problems_after(
            set_field(0, "required_plan_steps", 99))))
        self.assertTrue(any("未脱敏" in p for p in problems_after(
            set_field(0, "turns", ["13800138000", "13800138000"]))))
        self.assertTrue(any("未脱敏" in p for p in problems_after(
            set_field(0, "sub_questions", ["联系 a@b.com"]))))
        self.assertTrue(any("synthetic_marked_cases" in p for p in problems_after(
            lambda d: d["metadata"].__setitem__("synthetic_marked_cases", 0))))

    def test_holdout_is_isolated_from_dev_questions(self) -> None:
        dev = {c["q"] for c in load_cases("dev")}
        holdout = {c["q"] for c in load_cases("holdout")}
        self.assertFalse(dev & holdout)


if __name__ == "__main__":
    unittest.main()
