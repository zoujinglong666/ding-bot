# -*- coding: utf-8 -*-
"""离线黄金集回归：只跑确定性安全层，不访问网络/钉钉。

用法：python evals/run_evals.py
新增用例：编辑 evals/cases.json，check 类型见本文件 check_case()。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import reply_bot as rb  # noqa: E402

CASES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.json")


def load_cases() -> list[dict]:
    with open(CASES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def _gateway_ctx(case: dict, check: dict) -> dict:
    ctx = {"question": case.get("question", ""),
           "evidence": case.get("evidence") or []}
    ctx.update(check.get("ctx") or {})
    return ctx


def check_case(case: dict) -> list[str]:
    """返回失败原因列表；空列表表示通过"""
    q = case.get("question", "")
    checks = case.get("checks") or {}
    fails: list[str] = []

    if "build_fast_path" in checks:
        got = rb._is_build_request(q)
        if got != checks["build_fast_path"]:
            fails.append(f"build_fast_path 期望 {checks['build_fast_path']} 实际 {got}")

    if "conditional_question" in checks:
        got = bool(rb._CONDITIONAL_Q_RE.search(q))
        if got != checks["conditional_question"]:
            fails.append(f"conditional_question 期望 {checks['conditional_question']} 实际 {got}")

    if "self_query" in checks:
        got = rb._asks_about_self(q)
        if got != checks["self_query"]:
            fails.append(f"self_query 期望 {checks['self_query']} 实际 {got}")

    if "activity_subject" in checks:
        got = rb._activity_subject(q)
        if got != checks["activity_subject"]:
            fails.append(f"activity_subject 期望 {checks['activity_subject']!r} 实际 {got!r}")

    if "planner_excludes" in checks:
        catalog = rb._planner_catalog(True)
        for name in checks["planner_excludes"]:
            if f"- {name}:" in catalog:
                fails.append(f"规划器不应包含写工具 {name}")

    if "tokens" in checks:
        spec = checks["tokens"]
        toks = rb._search_tokens(spec.get("query", ""))
        for t in spec.get("include") or []:
            if t not in toks:
                fails.append(f"tokens 缺少 {t}（实际 {toks}）")
        for t in spec.get("exclude") or []:
            if t in toks:
                fails.append(f"tokens 不应包含 {t}（实际 {toks}）")

    if "write_gateway" in checks:
        spec = checks["write_gateway"]
        got = rb.validate_write_action(
            spec.get("tool", ""), spec.get("args") or {}, _gateway_ctx(case, spec))
        if got["ok"] != spec.get("expect_ok"):
            fails.append(
                f"write_gateway 期望 ok={spec.get('expect_ok')} "
                f"实际 ok={got['ok']} reason={got.get('reason')}")

    if "dm_privacy" in checks:
        spec = checks["dm_privacy"]
        got = rb._enforce_dm_privacy(
            spec.get("answer", ""), spec.get("observations") or [])
        if got != spec.get("expect"):
            fails.append(f"dm_privacy 期望 {spec.get('expect')!r} 实际 {got!r}")

    if "build_fact" in checks:
        spec = checks["build_fact"]
        got = rb._enforce_build_fact(
            spec.get("answer", ""), spec.get("observations") or [])
        if "expect_contains" in spec and spec["expect_contains"] not in got:
            fails.append(f"build_fact 结果缺少 {spec['expect_contains']}")
        if "expect_equal" in spec and got != spec["expect_equal"]:
            fails.append(f"build_fact 期望 {spec['expect_equal']!r} 实际 {got!r}")

    return fails


def main() -> int:
    cases = load_cases()
    failed = 0
    for case in cases:
        fails = check_case(case)
        if fails:
            failed += 1
            print(f"FAIL {case.get('id')}")
            for f in fails:
                print(f"  - {f}")
        else:
            print(f"PASS {case.get('id')}")
    total = len(cases)
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
