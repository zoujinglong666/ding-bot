# -*- coding: utf-8 -*-
"""证据化测试运行器。

设计目标（对应「测试必须真实反映实际运行」的要求）：
1. 每个用例必须显式声明预期值（expected），运行后记录实际值（actual）。
2. 任何异常都如实记录 traceback，并附带可复现步骤（repro）。
3. 外部依赖不可用、或会产生副作用的用例，必须显式登记为 NOT_RUN，
   不允许静默跳过，更不允许把「没跑」算成「通过」。
4. 报告里区分 unit（模拟外部 IO）、integration-readonly（真实只读调用）、
   integration-write（有副作用，默认不执行）。
"""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from typing import Any
from collections.abc import Callable

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_ERROR = "ERROR"
STATUS_NOT_RUN = "NOT_RUN"

KIND_UNIT = "unit"
KIND_READONLY = "integration-readonly"
KIND_WRITE = "integration-write"


@dataclass
class Case:
    """一个可验证的场景。run() 返回实际值，与 expected 按 match 规则比对。"""
    name: str
    scenario: str
    expected: str
    run: Callable[[], Any] | None = None
    match: str = "contains"          # eq | contains | not_contains | custom
    custom: Callable[[Any], bool] | None = None
    repro: str = ""
    kind: str = KIND_UNIT
    skip_reason: str = ""            # 非空则登记为 NOT_RUN

    @property
    def is_runnable(self) -> bool:
        return self.run is not None and not self.skip_reason


@dataclass
class CaseResult:
    case: Case
    status: str
    actual: str = ""
    error: str = ""
    traceback_text: str = ""
    duration_ms: int = 0

    @property
    def passed(self) -> bool:
        return self.status == STATUS_PASS


def _matches(case: Case, actual: Any) -> bool:
    text = actual if isinstance(actual, str) else repr(actual)
    if case.match == "eq":
        return text == case.expected
    if case.match == "contains":
        return case.expected in text
    if case.match == "not_contains":
        return case.expected not in text
    if case.match == "custom":
        return bool(case.custom(actual)) if case.custom else False
    raise ValueError(f"未知的 match 规则: {case.match}")


def run_case(case: Case) -> CaseResult:
    if not case.is_runnable:
        return CaseResult(case=case, status=STATUS_NOT_RUN,
                          actual=f"未执行：{case.skip_reason or '无 run 函数'}")
    started = time.perf_counter()
    try:
        actual = case.run()
    except Exception as exc:  # noqa: BLE001 - 必须如实记录任何异常
        return CaseResult(
            case=case, status=STATUS_ERROR, actual="（运行抛异常，无返回值）",
            error=f"{type(exc).__name__}: {exc}",
            traceback_text=traceback.format_exc(),
            duration_ms=int((time.perf_counter() - started) * 1000))
    duration = int((time.perf_counter() - started) * 1000)
    text = actual if isinstance(actual, str) else repr(actual)
    ok = _matches(case, actual)
    return CaseResult(case=case,
                      status=STATUS_PASS if ok else STATUS_FAIL,
                      actual=text, duration_ms=duration)


def run_cases(cases: list[Case], kinds: set[str] | None = None) -> list[CaseResult]:
    results = []
    for case in cases:
        if kinds and case.kind not in kinds:
            continue
        results.append(run_case(case))
    return results


def summarize(results: list[CaseResult]) -> dict:
    by_status: dict[str, int] = {}
    by_kind: dict[str, dict[str, int]] = {}
    for r in results:
        by_status[r.status] = by_status.get(r.status, 0) + 1
        kind = by_kind.setdefault(r.case.kind, {})
        kind[r.status] = kind.get(r.status, 0) + 1
    return {"total": len(results), "by_status": by_status, "by_kind": by_kind}


def render_report(results: list[CaseResult]) -> str:
    summary = summarize(results)
    lines: list[str] = []
    lines.append("# 证据化测试报告")
    lines.append("")
    lines.append(f"- 用例总数：{summary['total']}")
    for status in (STATUS_PASS, STATUS_FAIL, STATUS_ERROR, STATUS_NOT_RUN):
        lines.append(f"- {status}：{summary['by_status'].get(status, 0)}")
    lines.append("")
    lines.append("## 分类统计")
    lines.append("")
    lines.append("| 类型 | PASS | FAIL | ERROR | NOT_RUN |")
    lines.append("|---|---|---|---|---|")
    for kind, counts in sorted(summary["by_kind"].items()):
        lines.append(f"| {kind} | {counts.get(STATUS_PASS, 0)} | {counts.get(STATUS_FAIL, 0)} "
                     f"| {counts.get(STATUS_ERROR, 0)} | {counts.get(STATUS_NOT_RUN, 0)} |")
    lines.append("")
    lines.append("## 逐用例预期 vs 实际")
    lines.append("")
    lines.append("| # | 用例 | 类型 | 预期 | 实际 | 结果 | 耗时(ms) |")
    lines.append("|---|---|---|---|---|---|---|")
    for i, r in enumerate(results, 1):
        expected = r.case.expected.replace("|", "\\|").replace("\n", " ")[:160]
        actual = r.actual.replace("|", "\\|").replace("\n", " ")[:200]
        lines.append(f"| {i} | {r.case.name} | {r.case.kind} | {expected} | "
                     f"{actual} | {r.status} | {r.duration_ms} |")
    failures = [r for r in results if r.status in (STATUS_FAIL, STATUS_ERROR)]
    if failures:
        lines.append("")
        lines.append("## 失败详情与复现步骤")
        lines.append("")
        for r in failures:
            lines.append(f"### [{r.status}] {r.case.name}")
            lines.append("")
            lines.append(f"- 场景：{r.case.scenario}")
            lines.append(f"- 预期：{r.case.expected}")
            lines.append(f"- 实际：{r.actual}")
            if r.error:
                lines.append(f"- 错误：{r.error}")
            if r.case.repro:
                lines.append(f"- 复现步骤：{r.case.repro}")
            if r.traceback_text:
                lines.append("- Traceback：")
                lines.append("")
                lines.append("```text")
                lines.append(r.traceback_text.strip())
                lines.append("```")
            lines.append("")
    not_run = [r for r in results if r.status == STATUS_NOT_RUN]
    if not_run:
        lines.append("")
        lines.append("## 未验证项（未执行，不计入通过）")
        lines.append("")
        for r in not_run:
            lines.append(f"- {r.case.name}：{r.actual}")
    return "\n".join(lines)


def has_blocking_failure(results: list[CaseResult]) -> bool:
    return any(r.status in (STATUS_FAIL, STATUS_ERROR) for r in results)
