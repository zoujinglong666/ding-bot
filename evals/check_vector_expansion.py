# -*- coding: utf-8 -*-
"""CI 门禁：扩展向量安全意图白名单的 precision 必须可验证。

只把「真正被向量路由放行过」的样本计入 precision：弃权样本交给 LLM，
不影响「一旦放行有多准」。任何错误放行（该弃权却放行）直接判失败。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.agent_core.semantic_router import EXPANDED_ROUTE_INTENTS  # noqa: E402
from evals.person_cases import PERSON_CASES  # noqa: E402
from evals.run_evals import evaluate  # noqa: E402

MIN_PRECISION = 0.95
MIN_ACCEPTED = 5  # 至少要有这么多放行样本，否则 precision 没有统计意义


def check() -> tuple[list[str], dict]:
    rep = evaluate("vector", PERSON_CASES)
    problems: list[str] = []
    if rep["wrong_accept"]:
        problems.append(f"错误放行 {len(rep['wrong_accept'])} 条（必须为 0）")
    total_accepted = 0
    for intent in sorted(EXPANDED_ROUTE_INTENTS):
        m = rep["metrics"].get(intent)
        if not m:
            continue
        accepted = m["tp"] + m["fp"]
        total_accepted += accepted
        if accepted and m["precision"] < MIN_PRECISION:
            problems.append(f"{intent} precision={m['precision']} < {MIN_PRECISION}")
    if total_accepted < MIN_ACCEPTED:
        problems.append(f"扩展意图仅放行 {total_accepted} 条 < {MIN_ACCEPTED}，"
                        "precision 不可验证")
    return problems, rep


def main() -> int:
    problems, rep = check()
    accepted = sum(m["tp"] + m["fp"] for m in rep["metrics"].values())
    print(f"[EXPAND] 人簇样本 {rep['total']}，放行 {accepted}，"
          f"错误放行 {len(rep['wrong_accept'])}")
    if problems:
        print("[EXPAND] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("[EXPAND] 通过：所有扩展意图放行样本 precision ≥ 0.95")
    return 0


if __name__ == "__main__":
    sys.exit(main())
