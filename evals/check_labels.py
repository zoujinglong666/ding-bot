# -*- coding: utf-8 -*-
"""标注集质量门禁：结构合法、问题去重、人簇覆盖达标。

真实日志进来之前，先保证标注集本身不会腐烂：
- 意图名必须在 ALLOWED_INTENTS 内（防止拼写错误让样本静默失效）；
- scope 必须在合法枚举内；
- 同一集合内问题不得重复（重复会把同一个错误放大成多个"命中"）；
- 人簇每个意图至少 PERSON_INTENT_MIN 条（重点保障）。

用法：
    python -X utf8 evals/check_labels.py
退出码 1 表示有问题。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.agent_core.intent_layer import SCOPES  # noqa: E402
from app.intent.agent_intent import ALLOWED_INTENTS  # noqa: E402
from evals.dataset import (GOLD_CASES, PARAPHRASE_ABSTAIN_CASES,  # noqa: E402
                           PARAPHRASE_CASES, SCOPE_CASES)
from evals.person_cases import PERSON_CASES  # noqa: E402

# 人簇覆盖下限：任何一个意图样本不足，都会让该意图的 precision/recall 失真
PERSON_INTENT_MIN = 8
PERSON_TOTAL_MIN = 96
PERSON_INTENTS = (
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
)


def _check_set(name: str, cases: list[dict]) -> list[str]:
    problems: list[str] = []
    seen: dict[str, int] = {}
    for i, case in enumerate(cases):
        q = str(case.get("q") or "").strip()
        if not q:
            problems.append(f"{name}[{i}] 缺少问题文本")
            continue
        if q in seen:
            problems.append(f"{name} 问题重复：{q!r}（第 {seen[q]} 与第 {i} 条）")
        else:
            seen[q] = i
        intent = str(case.get("intent") or "").strip()
        if intent and intent not in ALLOWED_INTENTS:
            problems.append(f"{name} 非法意图 {intent!r}：{q!r}")
        scope = str(case.get("scope") or "").strip()
        if scope and scope not in SCOPES:
            problems.append(f"{name} 非法 scope {scope!r}：{q!r}")
    return problems


def check() -> list[str]:
    problems: list[str] = []
    problems += _check_set("GOLD_CASES", GOLD_CASES)
    problems += _check_set("PERSON_CASES", PERSON_CASES)
    problems += _check_set("PARAPHRASE_CASES", PARAPHRASE_CASES)
    problems += _check_set("PARAPHRASE_ABSTAIN_CASES", PARAPHRASE_ABSTAIN_CASES)
    problems += _check_set("SCOPE_CASES", SCOPE_CASES)

    counts: dict[str, int] = {}
    for case in PERSON_CASES:
        intent = str(case.get("intent") or "")
        counts[intent] = counts.get(intent, 0) + 1
    for intent in PERSON_INTENTS:
        if counts.get(intent, 0) < PERSON_INTENT_MIN:
            problems.append(
                f"人簇覆盖不足：{intent} 仅 {counts.get(intent, 0)} 条"
                f"（下限 {PERSON_INTENT_MIN}）")
    if len(PERSON_CASES) < PERSON_TOTAL_MIN:
        problems.append(f"人簇总量不足：{len(PERSON_CASES)} 条（下限 {PERSON_TOTAL_MIN}）")
    return problems


def summary() -> str:
    counts: dict[str, int] = {}
    for case in PERSON_CASES:
        intent = str(case.get("intent") or "")
        counts[intent] = counts.get(intent, 0) + 1
    rows = [f"- {i}: {counts.get(i, 0)}" for i in PERSON_INTENTS]
    return ("标注集："
            f"gold={len(GOLD_CASES)} person={len(PERSON_CASES)} "
            f"paraphrase={len(PARAPHRASE_CASES)}+{len(PARAPHRASE_ABSTAIN_CASES)} "
            f"scope={len(SCOPE_CASES)}\n人簇分布：\n" + "\n".join(rows))


def main() -> int:
    print(summary())
    problems = check()
    if problems:
        print("\n[LABELS] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\n[LABELS] 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
