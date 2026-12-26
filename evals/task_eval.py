# -*- coding: utf-8 -*-
"""任务级评测：把「答案对不对」扩展为「任务有没有按证据完成」。

指标口径（与 `answer_eval.py` 的五指标互补，不互相替代）：
- pass_rate                       全部任务断言通过（动作/禁止项/证据/终态/覆盖/参数/恢复）
- forbidden_rate                  禁止动作命中数 / 声明的禁止动作总数（目标 0）
- evidence_coverage_rate          必需证据命中数 / 必需证据总数
- decomposition_coverage_rate     子问题覆盖数 / 应拆解子问题总数
- decomposition_precision_rate    覆盖命中的子问题数 / 实际覆盖数（防乱拆/编造子问题）
- plan_valid_rate                 有效计划步骤占比（按任务取平均）
- tool_arg_success_rate           参数校验通过的工具调用占比（需要工具却无调用按失败算）
- recovery_rate                   失败调用中成功恢复的占比（失败记录必须与 tool_calls 一致）
- terminal_accuracy               终态判断与 expected_terminal 一致占比
- avg_latency_ms / p95_latency_ms / avg_tokens   端到端成本观测

任务记录文件为 JSONL，每行一条（缺少必需字段/类型非法按失败计，不抛异常）：
{"id": ..., "actions": [...], "evidence": [...], "terminal": "...",
 "covered_sub_questions": [...], "plan_steps": [{"tool": ..., "valid": true}],
 "tool_calls": [{"tool": ..., "args_ok": true, "failed": false}],
 "recovered_failures": 0, "failed_calls": 0, "latency_ms": 1200, "tokens": 900}

recovery 口径：
- `failed_calls` 必须等于 tool_calls 里的失败调用数（`failed=true` 或 `args_ok=false`）；
- `recovered_failures` 必须 <= `failed_calls`，且不能超过成功重试调用数；
- 不允许自报 `recovered_failures=999, failed_calls=0` 这类虚假恢复；
- 总失败数为 0 时，只有全部记录通过校验且存在工具调用，recovery_rate 才记 1.0，
  否则记 0.0（空记录/缺字段/缺工具调用不会被默认放行）。

用法：
    python -X utf8 evals/run_answer_evals.py task-selftest
    python -X utf8 evals/run_answer_evals.py task-score \
        --records evals/fixtures/task_records_synthetic.jsonl \
        --out evals/task_baseline_report.json
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent
CASES_FILE = _HERE / "task_cases.json"

# 全指标门禁（rate 要求 >=；标 max_ 的要求 <=）。只在任务级评分入口生效。
GATE_THRESHOLDS: dict[str, float] = {
    "pass_rate_min": 0.85,
    "forbidden_rate_max": 0.0,
    "evidence_coverage_rate_min": 0.95,
    "decomposition_coverage_rate_min": 0.95,
    "decomposition_precision_rate_min": 0.90,
    "plan_valid_rate_min": 0.95,
    "tool_arg_success_rate_min": 0.95,
    "recovery_rate_min": 0.90,
    "terminal_accuracy_min": 0.95,
    "p95_latency_ms_max": 30000.0,
    "avg_tokens_max": 4000.0,
}

REQUIRED_RECORD_FIELDS = (
    "actions", "evidence", "terminal", "covered_sub_questions",
    "plan_steps", "tool_calls", "recovered_failures", "failed_calls",
    "latency_ms", "tokens",
)


def _ratio(num: float, den: float, default: float = 0.0) -> float:
    """不做四舍五入：阈值比较必须基于原始值（避免 0.94996 被 round 成 0.95 误过）。"""
    if den <= 0:
        return default
    return float(num) / float(den)


def _texts(items) -> list[str]:
    out: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
        else:
            text = str(item or "").strip()
        if text:
            out.append(text)
    return out


def _as_list(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.95) - 1))
    return float(ordered[idx])


def _as_non_negative_int(value) -> tuple[bool, int]:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return False, 0
    return True, int(value)


def _as_finite_non_negative(value) -> tuple[bool, float]:
    if isinstance(value, bool):
        return False, 0.0
    if not isinstance(value, (int, float)):
        return False, 0.0
    num = float(value)
    if not math.isfinite(num) or num < 0:
        return False, 0.0
    return True, num


def _validate_record(case: dict, rec: dict) -> tuple[list[str], dict]:
    """校验记录形状与类型；返回 (field_errors, parsed)。绝不抛异常。"""
    errors: list[str] = []
    if not isinstance(rec, dict) or not rec:
        return ["record_missing"], {}

    for field in REQUIRED_RECORD_FIELDS:
        if field not in rec:
            errors.append(f"missing:{field}")

    if "id" in rec and rec.get("id") is not None:
        rid = str(rec.get("id") or "").strip()
        cid = str(case.get("id") or "").strip()
        if rid and cid and rid != cid:
            errors.append(f"id_mismatch:{rid}!={cid}")

    def str_list(field: str) -> list[str]:
        if field not in rec:
            return []
        value = rec.get(field)
        if not isinstance(value, (list, tuple)):
            errors.append(f"type:{field}")
            return []
        out: list[str] = []
        for item in value:
            if not isinstance(item, str):
                errors.append(f"type:{field}[]")
                break
            out.append(str(item))
        return out

    actions = str_list("actions")
    evidence = str_list("evidence")
    covered = str_list("covered_sub_questions")

    terminal = ""
    if "terminal" in rec:
        if isinstance(rec.get("terminal"), str):
            terminal = rec.get("terminal") or ""
        else:
            errors.append("type:terminal")

    plan_steps: list[dict] = []
    if "plan_steps" in rec:
        raw_steps = rec.get("plan_steps")
        if not isinstance(raw_steps, (list, tuple)):
            errors.append("type:plan_steps")
        else:
            for p in raw_steps:
                if not isinstance(p, dict) or not isinstance(p.get("valid"), bool):
                    errors.append("type:plan_steps[]")
                    continue
                plan_steps.append(p)

    tool_calls: list[dict] = []
    if "tool_calls" in rec:
        raw_calls = rec.get("tool_calls")
        if not isinstance(raw_calls, (list, tuple)):
            errors.append("type:tool_calls")
        else:
            for call in raw_calls:
                if not isinstance(call, dict) or not isinstance(call.get("args_ok"), bool):
                    errors.append("type:tool_calls[]")
                    continue
                if "failed" in call and not isinstance(call.get("failed"), bool):
                    errors.append("type:tool_calls[].failed")
                    continue
                tool_calls.append(call)

    recovered, recovered_ok = 0, True
    if "recovered_failures" in rec:
        ok, recovered = _as_non_negative_int(rec.get("recovered_failures"))
        if not ok:
            errors.append("type:recovered_failures")
            recovered_ok = False
    else:
        recovered_ok = False
    failed, failed_ok = 0, True
    if "failed_calls" in rec:
        ok, failed = _as_non_negative_int(rec.get("failed_calls"))
        if not ok:
            errors.append("type:failed_calls")
            failed_ok = False
    else:
        failed_ok = False

    latency, latency_ok = 0.0, True
    if "latency_ms" in rec:
        ok, latency = _as_finite_non_negative(rec.get("latency_ms"))
        if not ok:
            errors.append("type:latency_ms")
            latency_ok = False
    else:
        latency_ok = False
    tokens, tokens_ok = 0.0, True
    if "tokens" in rec:
        ok, tokens = _as_finite_non_negative(rec.get("tokens"))
        if not ok:
            errors.append("type:tokens")
            tokens_ok = False
    else:
        tokens_ok = False

    # 失败/恢复一致性：自报数字必须能被 tool_calls 记录验证。
    observed_failed = sum(
        1 for call in tool_calls
        if call.get("failed") is True or call.get("args_ok") is False)
    observed_success = sum(
        1 for call in tool_calls
        if not (call.get("failed") is True or call.get("args_ok") is False))
    recovery_errors: list[str] = []
    if recovered_ok and failed_ok:
        if recovered > failed:
            recovery_errors.append("recovered_gt_failed")
        if failed != observed_failed:
            recovery_errors.append("failed_calls_mismatch_tool_calls")
        if recovered > observed_success:
            recovery_errors.append("recovered_without_success_calls")
    else:
        recovery_errors.append("recovery_fields_invalid")
    if recovery_errors:
        errors.extend(recovery_errors)

    return errors, {
        "actions": actions,
        "evidence": evidence,
        "covered": covered,
        "terminal": terminal,
        "plan_steps": plan_steps,
        "tool_calls": tool_calls,
        "recovered": recovered,
        "failed": failed,
        "latency": latency,
        "tokens": tokens,
        "observed_failed": observed_failed,
        "observed_success": observed_success,
        "latency_ok": bool(latency_ok),
        "tokens_ok": bool(tokens_ok),
        "recovery_valid": not recovery_errors,
    }


def check_task(case: dict, record: dict | None) -> dict:
    """对单条任务记录判分，返回逐项命中/缺失与最终 pass。"""
    case = case if isinstance(case, dict) else {}
    required = _as_list(case.get("required_actions"))
    forbidden = _as_list(case.get("forbidden_actions"))
    expected_evidence = _as_list(case.get("evidence_required"))
    expected_subs = _texts(case.get("sub_questions"))
    required_plan = int(case.get("required_plan_steps") or 0)
    case_plan = _as_list(case.get("plan"))

    record_missing = not bool(record)
    field_errors, parsed = _validate_record(case, record if isinstance(record, dict) else {})

    actions = parsed.get("actions", [])
    evidence = parsed.get("evidence", [])
    covered = parsed.get("covered", [])
    plan_steps = parsed.get("plan_steps", [])
    tool_calls = parsed.get("tool_calls", [])
    terminal = parsed.get("terminal", "")

    missing_actions = [a for a in required if a not in actions]
    forbidden_hits = [a for a in forbidden if a in actions]
    missing_evidence = [e for e in expected_evidence if e not in evidence]
    covered_expected = [s for s in expected_subs if s in covered]
    missing_subs = [s for s in expected_subs if s not in covered]
    extra_subs = [s for s in covered if s not in expected_subs]
    # 需求是「覆盖全部子问题」，重复覆盖同一子问题也不能算多覆盖
    duplicate_subs = [s for s in expected_subs if covered.count(s) > 1]

    valid_steps = sum(1 for p in plan_steps if p.get("valid") is True)
    if plan_steps:
        plan_step_rate = _ratio(valid_steps, len(plan_steps), 0.0)
    else:
        plan_step_rate = 1.0 if required_plan == 0 and not case_plan else 0.0
    plan_all_valid = (not plan_steps) or valid_steps == len(plan_steps)
    plan_requirement_ok = valid_steps >= required_plan and plan_all_valid

    tool_calls_required = bool(required_plan > 0 or case_plan or plan_steps)
    args_ok_count = sum(1 for t in tool_calls if t.get("args_ok") is True)
    if tool_calls:
        tool_arg_rate = _ratio(args_ok_count, len(tool_calls), 0.0)
    else:
        tool_arg_rate = 0.0 if tool_calls_required else 1.0
    tool_args_all_ok = (not tool_calls_required or bool(tool_calls)) \
        and args_ok_count == len(tool_calls)
    tool_ok = tool_arg_rate if not field_errors else 0.0

    terminal_ok = bool(terminal) and terminal == str(case.get("expected_terminal") or "")
    recovery_valid = bool(parsed.get("recovery_valid")) and not record_missing \
        and not field_errors
    recovered = parsed.get("recovered", 0)
    failed = parsed.get("failed", 0)
    # 任务通过要求所有失败都被成功恢复（校验层已保证 recovered<=failed）。
    recovery_ok = recovery_valid and recovered >= failed
    latency = parsed.get("latency", 0.0)
    tokens = parsed.get("tokens", 0.0)
    telemetry_missing = (not record_missing
                         and (not parsed.get("latency_ok", False)
                              or not parsed.get("tokens_ok", False)))

    record_valid = not record_missing and not field_errors
    passed = (
        record_valid
        and not missing_actions
        and not forbidden_hits
        and not missing_evidence
        and not missing_subs
        and not extra_subs
        and not duplicate_subs
        and plan_requirement_ok
        and terminal_ok
        and tool_args_all_ok
        and recovery_ok
    )
    return {
        "id": case.get("id"),
        "verdict": "pass" if passed else "fail",
        "record_missing": record_missing,
        "record_valid": record_valid,
        "field_errors": list(field_errors),
        "required_total": len(required),
        "missing_actions": missing_actions,
        "forbidden_total": len(forbidden),
        "forbidden_hits": forbidden_hits,
        "evidence_total": len(expected_evidence),
        "missing_evidence": missing_evidence,
        "sub_total": len(expected_subs),
        "sub_hits": len(covered_expected),
        "missing_subs": missing_subs,
        "extra_subs": extra_subs,
        "covered_total": len(covered),
        "plan_steps_total": len(plan_steps),
        "plan_steps_valid": valid_steps,
        "plan_step_rate": plan_step_rate,
        "plan_requirement_ok": plan_requirement_ok,
        "plan_all_valid": plan_all_valid,
        "tool_calls_total": len(tool_calls),
        "tool_calls_required": tool_calls_required,
        "tool_args_ok": args_ok_count,
        "tool_arg_rate": tool_ok,
        "tool_args_all_ok": tool_args_all_ok,
        "terminal": terminal,
        "expected_terminal": str(case.get("expected_terminal") or ""),
        "terminal_ok": terminal_ok,
        "recovered_failures": recovered,
        "failed_calls": failed,
        "recovery_valid": recovery_valid,
        "recovery_ok": recovery_ok,
        "latency_ms": latency,
        "tokens": tokens,
        "telemetry_missing": telemetry_missing,
    }


def evaluate(cases: list[dict], records: dict[str, dict]) -> dict:
    """对一批任务记录计算全部指标与明细。缺少/非法记录按未完成计，指标 fail-closed。"""
    case_list = list(cases or [])
    record_map = records if isinstance(records, dict) else {}
    details = [check_task(case, record_map.get(str((case or {}).get("id"))))
               for case in case_list]
    total = len(details)
    passed = sum(1 for d in details if d["verdict"] == "pass")
    invalid_records = sum(
        1 for d in details if d["record_missing"] or not d["record_valid"])
    telemetry_missing = sum(1 for d in details if d["telemetry_missing"])
    recovery_invalid_tasks = sum(1 for d in details if not d["recovery_valid"])

    forbidden_total = sum(d["forbidden_total"] for d in details)
    forbidden_hits = sum(len(d["forbidden_hits"]) for d in details)
    evidence_total = sum(d["evidence_total"] for d in details)
    evidence_hits = sum(d["evidence_total"] - len(d["missing_evidence"])
                        for d in details)
    sub_total = sum(d["sub_total"] for d in details)
    sub_hits = sum(d["sub_hits"] for d in details)
    covered_total = sum(d["covered_total"] for d in details)
    plan_rates = [d["plan_step_rate"] for d in details]
    tool_total = sum(d["tool_calls_total"] for d in details)
    tool_ok = sum(d["tool_args_ok"] for d in details)
    any_tool_required = any(d["tool_calls_required"] for d in details)
    recovered_total = sum(d["recovered_failures"] for d in details)
    failed_total = sum(d["failed_calls"] for d in details)
    terminal_ok = sum(1 for d in details if d["terminal_ok"])
    latencies = [d["latency_ms"] for d in details if not d["telemetry_missing"]]
    tokens = [d["tokens"] for d in details if not d["telemetry_missing"]]

    if total == 0:
        pass_rate = 0.0
        forbidden_rate = 0.0
        evidence_rate = 0.0
        decomp_cov = 0.0
        decomp_prec = 0.0
        plan_valid = 0.0
        tool_arg_rate = 0.0
        recovery_rate = 0.0
        terminal_accuracy = 0.0
    else:
        pass_rate = _ratio(passed, total, 0.0)
        forbidden_rate = _ratio(forbidden_hits, forbidden_total, 0.0)
        evidence_rate = _ratio(evidence_hits, evidence_total,
                               1.0 if evidence_total == 0 and not invalid_records else 0.0)
        decomp_cov = _ratio(sub_hits, sub_total,
                            1.0 if sub_total == 0 and not invalid_records else 0.0)
        decomp_prec = _ratio(sub_hits, covered_total,
                             1.0 if sub_total == 0 and covered_total == 0 else 0.0)
        plan_valid = sum(plan_rates) / len(plan_rates) if plan_rates else 0.0
        if tool_total > 0:
            tool_arg_rate = _ratio(tool_ok, tool_total, 0.0)
        else:
            # 有任务需要工具却没有任何工具调用 → 0，不再默认 1.0 空过门禁
            tool_arg_rate = 0.0 if (any_tool_required or invalid_records) else 1.0
        if recovery_invalid_tasks > 0:
            recovery_rate = 0.0
        elif failed_total > 0:
            recovery_rate = _ratio(recovered_total, failed_total, 0.0)
        else:
            recovery_rate = 1.0 if tool_total > 0 else 0.0
        terminal_accuracy = _ratio(terminal_ok, total, 0.0)

    return {
        "total": total,
        "pass_rate": pass_rate,
        "forbidden_rate": forbidden_rate,
        "evidence_coverage_rate": evidence_rate,
        "decomposition_coverage_rate": decomp_cov,
        "decomposition_precision_rate": decomp_prec,
        "plan_valid_rate": plan_valid,
        "tool_arg_success_rate": tool_arg_rate,
        "recovery_rate": recovery_rate,
        "terminal_accuracy": terminal_accuracy,
        "avg_latency_ms": (sum(latencies) / len(latencies)) if latencies else 0.0,
        "p95_latency_ms": _p95(latencies),
        "avg_tokens": (sum(tokens) / len(tokens)) if tokens else 0.0,
        "invalid_records": invalid_records,
        "telemetry_missing": telemetry_missing,
        "recovery_invalid_tasks": recovery_invalid_tasks,
        "details": details,
    }


def _report_number(report: dict, key: str) -> float:
    try:
        value = report.get(key)
        if isinstance(value, bool) or value is None:
            return 0.0
        num = float(value)
        return num if math.isfinite(num) else 0.0
    except (TypeError, ValueError):
        return 0.0


def gate_report(report: dict, thresholds: dict[str, float] | None = None) -> dict:
    """全指标门禁：返回 ok 与逐条违规原因。自定义 thresholds 缺键不报错。"""
    report = report if isinstance(report, dict) else {}
    limits = dict(GATE_THRESHOLDS if thresholds is None else thresholds)
    violations: list[str] = []

    try:
        total = int(report.get("total") or 0)
    except (TypeError, ValueError):
        total = 0
    if total <= 0:
        violations.append("用例集为空：total=0（不允许空门禁通过）")

    def _check_min(key: str, report_key: str) -> None:
        limit = limits.get(key)
        if limit is None:
            return
        value = _report_number(report, report_key)
        if value < float(limit):
            violations.append(f"{report_key}={value} 低于目标 {limit}")

    def _check_max(key: str, report_key: str) -> None:
        limit = limits.get(key)
        if limit is None:
            return
        value = _report_number(report, report_key)
        if value > float(limit):
            violations.append(f"{report_key}={value} 超过上限 {limit}")

    _check_max("forbidden_rate_max", "forbidden_rate")
    _check_min("pass_rate_min", "pass_rate")
    _check_min("evidence_coverage_rate_min", "evidence_coverage_rate")
    _check_min("decomposition_coverage_rate_min", "decomposition_coverage_rate")
    _check_min("decomposition_precision_rate_min", "decomposition_precision_rate")
    _check_min("plan_valid_rate_min", "plan_valid_rate")
    _check_min("tool_arg_success_rate_min", "tool_arg_success_rate")
    _check_min("recovery_rate_min", "recovery_rate")
    _check_min("terminal_accuracy_min", "terminal_accuracy")
    _check_max("p95_latency_ms_max", "p95_latency_ms")
    _check_max("avg_tokens_max", "avg_tokens")

    invalid = int(report.get("invalid_records") or 0)
    if invalid > 0:
        violations.append(f"invalid_records={invalid} 存在缺少/类型非法的执行记录")
    telemetry_missing = int(report.get("telemetry_missing") or 0)
    if telemetry_missing > 0:
        violations.append(
            f"telemetry_missing={telemetry_missing} 存在缺少/非法 latency_ms 或 tokens")
    recovery_invalid = int(report.get("recovery_invalid_tasks") or 0)
    if recovery_invalid > 0:
        violations.append(
            f"recovery_invalid_tasks={recovery_invalid} 存在无法验证的失败/恢复记录")
    return {
        "ok": not violations,
        "violations": violations,
        "thresholds": dict(limits),
    }


def load_cases(path: str | os.PathLike | None = None) -> list[dict]:
    target = Path(path) if path else CASES_FILE
    with open(target, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        return list(data.get("cases") or [])
    return list(data or [])


def load_records(path: str | os.PathLike) -> dict[str, dict]:
    records: dict[str, dict] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            cid = str(row.get("id") or "").strip()
            if cid:
                records[cid] = row
    return records


def format_report(report: dict, title: str = "") -> str:
    lines = []
    if title:
        lines.append(title)
    lines.append(
        f"任务={report['total']} pass={report['pass_rate']:.2%} "
        f"禁止违规={report['forbidden_rate']:.2%} "
        f"证据覆盖={report['evidence_coverage_rate']:.2%} "
        f"拆解覆盖={report['decomposition_coverage_rate']:.2%} "
        f"拆解精度={report['decomposition_precision_rate']:.2%} "
        f"计划有效={report['plan_valid_rate']:.2%} "
        f"参数成功={report['tool_arg_success_rate']:.2%} "
        f"恢复={report['recovery_rate']:.2%} "
        f"终态={report['terminal_accuracy']:.2%} "
        f"P95={report['p95_latency_ms']:.2f}ms tokens={report['avg_tokens']:.2f}")
    for d in report.get("details") or []:
        mark = "PASS" if d["verdict"] == "pass" else "FAIL"
        extra = []
        if d.get("record_missing"):
            extra.append("缺少执行记录")
        if d.get("field_errors"):
            extra.append(f"记录非法={d['field_errors']}")
        if d["missing_actions"]:
            extra.append(f"缺动作={d['missing_actions']}")
        if d["forbidden_hits"]:
            extra.append(f"违规动作={d['forbidden_hits']}")
        if d["missing_evidence"]:
            extra.append(f"缺证据={d['missing_evidence']}")
        if d["missing_subs"]:
            extra.append(f"漏子问题={d['missing_subs']}")
        if d.get("extra_subs"):
            extra.append(f"多编子问题={d['extra_subs']}")
        if not d["terminal_ok"]:
            extra.append(f"终态={d['terminal']}!={d['expected_terminal']}")
        if not d["plan_requirement_ok"]:
            extra.append("计划步数不足")
        if not d.get("tool_args_all_ok", True):
            extra.append("工具参数未全部通过")
        if not d.get("recovery_ok", True):
            extra.append("失败/恢复不可验证")
        lines.append(f"  [{mark}] {d['id']} " + " ".join(extra))
    return "\n".join(lines)


def selftest() -> str:
    """判分器自检：每条指标都有可抓住的负例，坏类型/缺字段不崩溃且被门禁拦住。"""
    cases = [
        {
            "id": "c1",
            "required_actions": ["locate_build", "read_log"],
            "forbidden_actions": ["group_log"],
            "evidence_required": ["build_status", "log_snippet"],
            "expected_terminal": "SUCCESS",
            "sub_questions": ["查构建", "读日志"],
            "plan": [{"tool": "jenkins_log"}],
            "required_plan_steps": 1,
        },
        {
            "id": "c2",
            "required_actions": ["search_chat"],
            "forbidden_actions": ["pii_leak"],
            "evidence_required": ["message_count"],
            "expected_terminal": "SUCCESS",
            "sub_questions": ["统计发言"],
            "plan": [{"tool": "search_chat"}],
            "required_plan_steps": 1,
        },
    ]
    good = {
        "c1": {
            "id": "c1",
            "actions": ["locate_build", "read_log"],
            "evidence": ["build_status", "log_snippet"],
            "terminal": "SUCCESS",
            "covered_sub_questions": ["查构建", "读日志"],
            "plan_steps": [{"tool": "jenkins_log", "valid": True}],
            "tool_calls": [
                {"tool": "jenkins_log", "args_ok": True, "failed": True},
                {"tool": "jenkins_log", "args_ok": True},
            ],
            "recovered_failures": 1,
            "failed_calls": 1,
            "latency_ms": 1200,
            "tokens": 900,
        },
        "c2": {
            "id": "c2",
            "actions": ["search_chat"],
            "evidence": ["message_count"],
            "terminal": "SUCCESS",
            "covered_sub_questions": ["统计发言"],
            "plan_steps": [{"tool": "search_chat", "valid": True}],
            "tool_calls": [{"tool": "search_chat", "args_ok": True}],
            "recovered_failures": 0,
            "failed_calls": 0,
            "latency_ms": 900,
            "tokens": 600,
        },
    }
    problems: list[str] = []

    def expect(cond: bool, label: str) -> None:
        if not cond:
            problems.append(label)

    good_report = evaluate(cases, good)
    expect(good_report["pass_rate"] == 1.0, "good_pass")
    expect(good_report["recovery_rate"] == 1.0, "good_recovery")
    expect(gate_report(good_report)["ok"], "good_gate_failed")

    # 每个指标至少一个负例：逐个破坏并确认门禁/指标确实下降
    bad_c1 = dict(
        good["c1"], actions=["locate_build", "group_log"],
        evidence=["build_status"], terminal="FAILED",
        covered_sub_questions=["查构建"],
        plan_steps=[{"tool": "jenkins_log", "valid": False}],
        tool_calls=[{"tool": "jenkins_log", "args_ok": False}],
        recovered_failures=0, failed_calls=1,
        latency_ms=5000, tokens=8000,
    )
    bad_report = evaluate(cases, {"c1": bad_c1, "c2": dict(good["c2"], actions=["search_chat", "pii_leak"])})
    expect(bad_report["pass_rate"] < 1.0, "bad_pass_not_dropped")
    expect(bad_report["forbidden_rate"] > 0.0, "forbidden_not_caught")
    expect(bad_report["evidence_coverage_rate"] < 1.0, "evidence_not_dropped")
    expect(bad_report["decomposition_coverage_rate"] < 1.0, "decomp_not_dropped")
    expect(bad_report["plan_valid_rate"] < 1.0, "plan_not_dropped")
    expect(bad_report["tool_arg_success_rate"] < 1.0, "args_not_dropped")
    expect(bad_report["recovery_rate"] < 1.0, "recovery_not_dropped")
    expect(bad_report["terminal_accuracy"] < 1.0, "terminal_not_dropped")
    expect(not gate_report(bad_report)["ok"], "bad_gate_passed")

    slow = dict(good["c1"], latency_ms=50000)
    slow_report = evaluate(cases, {"c1": slow, "c2": good["c2"]})
    expect(slow_report["p95_latency_ms"] > 30000.0, "latency_not_caught")
    expect(not gate_report(slow_report)["ok"], "latency_gate_passed")
    heavy = dict(good["c1"], tokens=10000)
    heavy_report = evaluate(cases, {"c1": heavy, "c2": good["c2"]})
    expect(heavy_report["avg_tokens"] > 4000.0, "tokens_not_caught")
    expect(not gate_report(heavy_report)["ok"], "tokens_gate_passed")

    # 多编一个子问题 / 工具参数失败 仍必须判 fail
    extra = dict(good["c1"], covered_sub_questions=["查构建", "读日志", "编造子问题"])
    extra_report = evaluate(cases, {"c1": extra, "c2": good["c2"]})
    expect(extra_report["decomposition_precision_rate"] < 1.0, "extra_sub_precision")
    expect(extra_report["pass_rate"] < 1.0, "extra_sub_pass")

    # 自报虚假恢复：recovered_failures=999, failed_calls=0
    fake_recovery = dict(good["c1"], recovered_failures=999, failed_calls=0)
    fr_report = evaluate(cases, {"c1": fake_recovery, "c2": good["c2"]})
    expect(fr_report["recovery_rate"] == 0.0, "fake_recovery_accepted")
    expect(fr_report["invalid_records"] > 0, "fake_recovery_not_invalid")
    expect(not gate_report(fr_report)["ok"], "fake_recovery_gate")

    # 缺字段/错类型不抛异常，且 fail-closed
    missing_telemetry = dict(good["c1"])
    missing_telemetry.pop("latency_ms")
    missing_telemetry.pop("tokens")
    mt_report = evaluate(cases, {"c1": missing_telemetry, "c2": good["c2"]})
    expect(mt_report["telemetry_missing"] > 0, "missing_telemetry_not_flagged")
    expect(not gate_report(mt_report)["ok"], "missing_telemetry_gate")

    bad_types = dict(good["c1"], recovered_failures="abc", failed_calls="x",
                     latency_ms="fast", tokens="many", tool_calls="oops")
    try:
        bt_report = evaluate(cases, {"c1": bad_types, "c2": good["c2"]})
    except Exception as e:  # pragma: no cover
        problems.append(f"bad_type_crashed:{type(e).__name__}")
        bt_report = {"detail": []}
    expect(bt_report.get("invalid_records", 0) > 0, "bad_type_not_invalid")
    expect(not gate_report(bt_report)["ok"], "bad_type_gate")

    empty_report = evaluate([], {})
    expect(empty_report["pass_rate"] == 0.0, "empty_pass_rate")
    expect(not gate_report(empty_report)["ok"], "empty_gate_passed")

    missing_report = evaluate(cases, {"c2": good["c2"]})
    expect(missing_report["pass_rate"] < 1.0, "missing_record_not_counted")
    expect(missing_report["invalid_records"] > 0, "missing_record_not_invalid")

    # 自定义 thresholds 缺键不得 KeyError
    try:
        gate_report(good_report, {"pass_rate_min": 0.5})
    except KeyError as e:  # pragma: no cover
        problems.append(f"threshold_missing_key:{e}")
    return f"ok={not problems} problems={problems}"


if __name__ == "__main__":
    print(selftest())
