# -*- coding: utf-8 -*-
"""CI 对账：agent_intent.RULE_CONFIDENCE 必须等于规则层实测值。

规则一变（新增/调整正则），各意图的 precision 会变，置信度就必须跟着变；
否则模型会把「其实经常判错」的意图当成高置信结果直接执行。本脚本拦这种漂移。

用法：
    python -X utf8 evals/check_confidence.py
退出码 1 = 有意图的置信度与实测不符。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.intent.agent_intent import RULE_CONFIDENCE, UNMEASURED_RULE_INTENTS  # noqa: E402
from evals.measure_rule_confidence import measure  # noqa: E402

# 允许的浮点误差（表里保留两位小数）
TOL = 0.011


def check() -> tuple[list[str], dict[str, float]]:
    measured = measure()
    problems: list[str] = []
    for intent, value in sorted(measured.items()):
        got = RULE_CONFIDENCE.get(intent)
        if got is None:
            problems.append(
                f"{intent} 已能被规则判出，但 RULE_CONFIDENCE 未登记（实测 {value}）")
        elif abs(float(got) - value) > TOL:
            problems.append(
                f"{intent} 置信度={got} 与实测 {value} 不符（请重跑 "
                f"evals/measure_rule_confidence.py 更新）")
    for intent in sorted(RULE_CONFIDENCE):
        if intent in UNMEASURED_RULE_INTENTS:
            continue
        if intent not in measured:
            problems.append(
                f"{intent} 在 RULE_CONFIDENCE 里，但评测集中从未被规则判出（疑似死配置）")
    return problems, measured


def main() -> int:
    problems, measured = check()
    print("[CONF] 实测：" + "，".join(f"{k}={v}" for k, v in sorted(measured.items())))
    if problems:
        print("\n[CONF] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\n[CONF] 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
