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
    def test_structure_passes_with_warning(self) -> None:
        problems, warnings = validate_dataset(load_raw())
        self.assertEqual(problems, [])
        self.assertTrue(warnings, "非真实脱敏来源必须给出警告")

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

    def test_holdout_is_isolated_from_dev_questions(self) -> None:
        dev = {c["q"] for c in load_cases("dev")}
        holdout = {c["q"] for c in load_cases("holdout")}
        self.assertFalse(dev & holdout)


if __name__ == "__main__":
    unittest.main()
