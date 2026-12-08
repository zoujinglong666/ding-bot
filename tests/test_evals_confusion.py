# -*- coding: utf-8 -*-
"""回归：意图评测的混淆矩阵（gold×pred）与错误去向渲染。

混淆矩阵是「评测 → 改定义」闭环的入口，必须稳定：行列方向不能反，
弃权要单独成列，错误去向要按次数倒序，且不影响原有 gate 判定。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals import run_evals  # noqa: E402


def _predict(q: str) -> tuple[str | None, dict]:
    return _PRED.get(q), {"backend": "fake"}


_PRED: dict[str, str | None] = {}


class TestConfusionMatrix(unittest.TestCase):
    def setUp(self) -> None:
        _PRED.clear()
        # 用一个临时 layer 注入假预测器，避免触发模型/embedding
        run_evals.PREDICTORS["fake"] = _predict

    def tearDown(self) -> None:
        run_evals.PREDICTORS.pop("fake", None)

    def _cases(self) -> list[dict]:
        return [
            {"q": "a1", "intent": "alpha"},
            {"q": "a2", "intent": "alpha"},
            {"q": "b1", "intent": "beta"},
            {"q": "c1", "intent": "gamma"},
        ]

    def test_confusion_rows_are_gold_cols_are_pred(self) -> None:
        _PRED.update({"a1": "alpha", "a2": "beta", "b1": "beta", "c1": None})
        rep = run_evals.evaluate("fake", self._cases())
        conf = rep["confusion"]
        self.assertEqual(conf["alpha"], {"alpha": 1, "beta": 1})
        self.assertEqual(conf["beta"], {"beta": 1})
        self.assertEqual(conf["gamma"], {"（弃权）": 1})
        # 原有指标不受影响
        self.assertEqual(rep["metrics"]["alpha"]["tp"], 1)
        self.assertEqual(rep["metrics"]["alpha"]["fn"], 1)
        self.assertEqual(rep["metrics"]["beta"]["fp"], 1)

    def test_abstain_cases_not_in_confusion(self) -> None:
        _PRED.update({"a1": "alpha"})
        cases = [{"q": "a1", "intent": "alpha"},
                 {"q": "x1", "intent": "alpha", "expect_abstain": True}]
        rep = run_evals.evaluate("fake", cases)
        # 应弃权样本走 wrong_accept/abstain_ok，不污染混淆矩阵
        self.assertEqual(sum(sum(r.values()) for r in rep["confusion"].values()), 1)

    def test_render_contains_matrix_and_error_destinations(self) -> None:
        _PRED.update({"a1": "alpha", "a2": "beta", "b1": "beta", "c1": None})
        rep = run_evals.evaluate("fake", self._cases())
        text = "\n".join(run_evals.render_confusion(rep["confusion"]))
        self.assertIn("混淆矩阵", text)
        self.assertIn("| alpha | 1 | 1 |", text)  # 行=真值，列=预测
        self.assertIn("alpha → beta | 1", text)
        # 错误去向按次数倒序：alpha→beta 与 gamma→（弃权）各 1，但都在表内
        self.assertIn("gamma → （弃权）", text)

    def test_render_handles_empty(self) -> None:
        self.assertEqual(run_evals.render_confusion({}), [])

    def test_full_report_includes_confusion_section(self) -> None:
        _PRED.update({"a1": "beta", "a2": "alpha", "b1": "beta", "c1": "gamma"})
        rep = run_evals.evaluate("fake", self._cases())
        text = run_evals.render(rep, 0.0, 0.0)
        self.assertIn("## 混淆矩阵", text)
        self.assertIn("## 错误去向", text)
        self.assertIn("主要混淆：alpha→beta(1)", text)


if __name__ == "__main__":
    unittest.main()
