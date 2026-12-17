# -*- coding: utf-8 -*-
"""标注示例覆盖门禁（intent exemplars）。

两层检查：
1. 结构：ALLOWED_INTENTS 里每个意图都必须登记 ≥ MIN_PER_INTENT 条问法，
   否则该意图在 LLM prompt 里永远拿不到相似示例，长尾说法只能靠模型瞎猜。
2. 覆盖：把标注集里的问题当成查询，用运行时同一套检索（k=6）取示例，
   要求真值意图出现在结果里。

重要说明（不要误读成准确率）：
- INTENT_EXEMPLARS 最初就是从这些标注集里挑出来的，所以在标注集上
  hit@k 一定偏高，存在泄漏。这里度量的是「示例是否覆盖到了这类说法」，
  不是泛化准确率。
- 泛化准确率只能用 evals/promote_labels.py 从生产日志 promote 出来的
  留出集来量；新 badcase 进矿池前不得用本门禁的分数当验收结论。

用法：
    python -X utf8 evals/check_exemplars.py
退出码 1 表示覆盖不达标。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.agent_core.intent_exemplars import (  # noqa: E402
    INTENT_EXEMPLARS, INTENT_HINTS, retrieve_examples,
)
from app.intent.agent_intent import ALLOWED_INTENTS  # noqa: E402
from evals.dataset import GOLD_CASES, SCOPE_CASES  # noqa: E402
from evals.person_cases import PERSON_CASES  # noqa: E402

MIN_PER_INTENT = 2
# 与运行时一致：reply_bot.classify_intent_llm 注入 k=6 条示例
RETRIEVE_K = 6
MIN_COVERAGE = 0.95


def _labelled_cases() -> list[dict]:
    cases = GOLD_CASES + SCOPE_CASES + PERSON_CASES
    return [c for c in cases if str(c.get("intent") or "").strip()]


def check() -> tuple[list[str], float, list[str]]:
    problems: list[str] = []

    for intent in sorted(ALLOWED_INTENTS):
        examples = INTENT_EXEMPLARS.get(intent) or ()
        if len(examples) < MIN_PER_INTENT:
            problems.append(
                f"示例不足：{intent} 仅 {len(examples)} 条（下限 {MIN_PER_INTENT}）")
        if not INTENT_HINTS.get(intent):
            problems.append(f"缺少一句话区分说明：{intent}")
    for intent in sorted(set(INTENT_EXEMPLARS) - set(ALLOWED_INTENTS)):
        problems.append(f"未登记的意图出现在示例表：{intent}")
    for intent in sorted(set(INTENT_HINTS) - set(ALLOWED_INTENTS)):
        problems.append(f"未登记的意图出现在区分说明：{intent}")

    cases = _labelled_cases()
    missed: list[str] = []
    for case in cases:
        q = str(case["q"])
        want = str(case["intent"])
        got = [i for _, i in retrieve_examples(q, k=RETRIEVE_K)]
        if want not in got:
            missed.append(f"{q!r} 期望 {want}，实得 {got}")

    coverage = (len(cases) - len(missed)) / len(cases) if cases else 1.0
    if coverage < MIN_COVERAGE:
        problems.append(f"示例覆盖不足：{coverage:.3f} < {MIN_COVERAGE:.2f}")
    return problems, coverage, missed


def summary(coverage: float, missed: list[str]) -> str:
    lines = [
        f"示例表：{len(INTENT_EXEMPLARS)} 个意图 / "
        f"{sum(len(v) for v in INTENT_EXEMPLARS.values())} 条问法",
        f"覆盖：hit@{RETRIEVE_K}={coverage:.3f}"
        f"（泄漏集，仅代表覆盖，不代表泛化准确率）",
    ]
    if missed:
        lines.append("未覆盖：")
        lines += [f"  - {m}" for m in missed[:20]]
    return "\n".join(lines)


def main() -> int:
    problems, coverage, missed = check()
    print(summary(coverage, missed))
    if problems:
        print("\n[EXEMPLARS] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\n[EXEMPLARS] 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
