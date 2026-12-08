# -*- coding: utf-8 -*-
"""规则层置信度的「实测值」来源。

口径：Laplace 平滑精度 (tp + 1) / (tp + fp + 2)。
- 只统计该意图「真被规则判出来」的样本（tp + fp），因为置信度回答的是
  「我一旦判成 X，有多大把握是对的」，不是覆盖率；
- 加一平滑避免 12 条全中就直接写 1.0：样本越小，估值越保守。

为什么不用原始 precision：小样本全中会让置信度虚高，进而在「范围冲突」
（如「我的部门」被判 self）时跳过澄清。实测值必须对样本量负责。

agent_intent.RULE_CONFIDENCE 由本模块的口径生成，并由
evals/check_confidence.py 在 CI 里对账，防止「改了规则却忘了同步置信度」。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def laplace_confidence(tp: int, fp: int) -> float:
    """Laplace 平滑精度，保留两位小数。"""
    return round((tp + 1) / (tp + fp + 2), 2)


def measure(layer: str = "rule") -> dict[str, float]:
    """跑指定层评测，返回「意图 -> 实测置信度」。

    只保留真正被判出过的意图（tp + fp > 0）；从未触发的意图没有精度可言，
    不进入结果，调用方应回退到保守默认值。
    """
    from evals.run_evals import evaluate

    rep = evaluate(layer)
    out: dict[str, float] = {}
    for intent, m in rep["metrics"].items():
        # general 是「没归类成功」的兜底类，不是可执行的规则意图；
        # 它的 precision 度量的是错误吸收量，不能当置信度用。
        if intent == "general":
            continue
        tp, fp = int(m["tp"]), int(m["fp"])
        if tp + fp <= 0:
            continue
        out[intent] = laplace_confidence(tp, fp)
    return out


def main() -> int:
    values = measure()
    print("# 由 evals/measure_rule_confidence.py 生成，勿手改")
    print("RULE_CONFIDENCE = {")
    for intent in sorted(values):
        print(f'    "{intent}": {values[intent]},')
    print("}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
