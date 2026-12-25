# -*- coding: utf-8 -*-
"""基于日志切片的 Agent 自我修复。

闭环：
    agent_logs(request_traces/journal/console)
        → log_slice.build_log_slice（有界、脱敏，唯一归属）
        → diagnose_slice（确定性失败归因，唯一归属）
        → plan_repairs（安全修复动作白名单）
        → 可选有界模型反思（只补充根因/建议，不能改变动作白名单）
        → 写回：分层记忆（procedure/episode）+ 修复台账 + journal 观测

硬边界：
- 绝不自动执行写工具、绝不发送群/私聊消息（I1/I6）；
- 修复动作只允许 memory_procedure / memory_episode / escalate_admin；
- 模型反思失败按可选模型调用处理（purpose=self_repair），不影响主链；
- 每条 trace 最多处理一次（台账唯一 trace_id + 水位线），可审计、可回放隔离。

用法：
    python -X utf8 -m app.agent_core.self_repair run --once
    python -X utf8 -m app.agent_core.self_repair run --once --no-model
    python -X utf8 -m app.agent_core.self_repair status --limit 20
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.agent_core.log_slice import LogSlice, build_log_slice
from app.agent_core.pipeline.degrade import (
    OPTIONAL_MODEL_PURPOSES, is_billing_error, is_rate_limit,
)
from app.agent_core.repair_store import RepairStore
from app.agent_core.state_paths import state_path

# ---------- 配置（各只有一个归属点） ----------
SELF_REPAIR_ENABLED = os.getenv("SELF_REPAIR_ENABLED", "1") != "0"
SELF_REPAIR_MODEL = os.getenv("SELF_REPAIR_MODEL", "1") != "0"
SELF_REPAIR_INTERVAL = max(30, int(os.getenv("SELF_REPAIR_INTERVAL", "180") or 180))
SELF_REPAIR_MAX_TRACES = max(1, min(100, int(os.getenv("SELF_REPAIR_MAX_TRACES", "20") or 20)))
SELF_REPAIR_MODEL_MAX_CALLS = max(0, int(os.getenv("SELF_REPAIR_MODEL_MAX_CALLS", "8") or 8))
SELF_REPAIR_MODEL_TIMEOUT = max(3.0, float(os.getenv("SELF_REPAIR_MODEL_TIMEOUT", "15") or 15))
SELF_REPAIR_RECURRENCE_WINDOW_MIN = max(
    1, int(os.getenv("SELF_REPAIR_RECURRENCE_WINDOW_MIN", "30") or 30))
SELF_REPAIR_RECURRENCE_THRESHOLD = max(
    2, int(os.getenv("SELF_REPAIR_RECURRENCE_THRESHOLD", "3") or 3))

SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}
SAFE_ACTIONS = frozenset({"memory_procedure", "memory_episode", "escalate_admin"})

# 模型反思：只产出根因/建议/严重度，动作由确定性规则决定（安全由白名单保证）。
SELF_REPAIR_SYSTEM_PROMPT = (
    "你是钉钉群 AI 助手的自我修复分析器。只根据给出的脱敏日志切片分析本次回合的失败原因。\n"
    "严格输出一个 JSON 对象，不要输出其它内容，每个字段不超过 60 字："
    '{"root_cause":"一句话根因","advice":"可复用的安全操作规则","severity":"info|warning|critical"}。\n'
    "禁止建议自动执行写操作、发送消息、调用写工具或修改代码；"
    "拿不准就写「原因不确定」，不要编造切片里没有的事实。"
)

@dataclass(frozen=True)
class RepairKind:
    """一个失败大类的全部口径（中文名/默认建议/是否沉淀经验/是否升级/是否允许模型反思）。

    新增失败类型只在这张表登记一次，归因/修复计划/面板展示都读取这里；
    不再在多个字典和 if 分支里各维护一份。
    """

    label: str
    advice: str = ""
    learnable: bool = False
    escalate: bool = False
    model_reflection: bool = True


_REPAIR_KINDS: dict[str, RepairKind] = {
    "model_billing": RepairKind(
        "模型账户余额不足",
        "模型账户余额不足时停止重试，由管理员充值或更换 API Key 后再恢复；期间保留固定命令可用。",
        escalate=True, model_reflection=False),
    "model_rate_limit": RepairKind(
        "模型限流",
        "模型限流期间走固定命令或稍后重试，不要连续重试消耗额度。",
        learnable=True, model_reflection=False),
    "model_failure": RepairKind(
        "模型链路异常",
        "模型链路异常时明确告知用户原因并保留固定命令；恢复前不要用降级结果冒充正常答案。",
        learnable=True, escalate=True),
    "tool_timeout": RepairKind(
        "工具调用超时",
        "查询超时或预算不足时缩小查询范围/改用更具体条件，仍失败就如实说明并给出建议，不要同参数反复等待。",
        learnable=True),
    "tool_failure": RepairKind(
        "工具调用失败",
        "工具失败时不要猜测结果，按失败原因补齐参数或换查询方式，仍失败就如实告知用户。",
        learnable=True),
    "reply_qc_blocked": RepairKind(
        "回复质检拦截",
        "只使用工具证据里可引用的事实和数量，避免输出内部标记；被质检拦截时按安全说明回复。",
        learnable=True, escalate=True),
    "coverage_gap": RepairKind(
        "覆盖缺口",
        "多诉求问题要逐条覆盖；出现覆盖缺口先补查缺失子问题，仍无法确认就明确说明未覆盖部分。",
        learnable=True),
    "budget_exhausted": RepairKind(
        "处理时间预算耗尽",
        "处理时间不足时先保留已获得的证据并明确说明未完成部分，优先减少重复查询和缩小范围。",
        learnable=True),
    "turn_error": RepairKind(
        "回合执行异常",
        "出现未预期异常时先检查日志切片与工具证据，向用户说明原因并避免静默失败或重复发送。",
        escalate=True),
    "empty_answer": RepairKind(
        "最终答复为空",
        "出现空答复时检查模型与工具证据，向用户明确说明异常原因，不要静默或发送空消息。",
        escalate=True),
    "optional_model_failure": RepairKind(
        "可选辅助模型失败", model_reflection=False),
}
# 派生视图：标签给面板/观测，advice 给确定性修复计划（唯一数据源仍是 _REPAIR_KINDS）。
KIND_LABELS = {k: v.label for k, v in _REPAIR_KINDS.items()}
_ADVICE_BY_KIND = {k: v.advice for k, v in _REPAIR_KINDS.items()}


@dataclass
class Finding:
    kind: str
    severity: str
    summary: str
    detail: str = ""
    suggestion: str = ""
    tools: list[str] = field(default_factory=list)
    count: int = 1
    signature: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "summary": self.summary,
            "detail": self.detail[:300],
            "suggestion": self.suggestion[:300],
            "tools": list(self.tools),
            "count": int(self.count),
            "signature": self.signature or self.kind,
        }


@dataclass
class RepairPlan:
    primary_kind: str
    severity: str
    failure_kinds: list[str]
    actions: list[str]
    root_cause: str
    advice: str
    findings: list[Finding]
    recurrence: int = 0
    signature: str = ""


def _severity_max(values: list[str]) -> str:
    if not values:
        return "info"
    return max(values, key=lambda x: SEVERITY_ORDER.get(x, 0))


def _add_aggregated(store: dict[str, Finding], kind: str, severity: str,
                    summary: str, detail: str = "", suggestion: str = "",
                    tool: str = "", signature: str = "") -> None:
    # 同一大类下不同工具/不同失败原因分开统计：contacts 参数缺失与
    # run_calculation 语法错误不是同一问题，合并会丢建议并虚增重复次数。
    sig = signature or kind
    item = store.get(sig)
    if item is None:
        item = Finding(kind=kind, severity=severity, summary=summary,
                       detail=detail[:240], suggestion=suggestion[:240],
                       signature=sig)
        store[sig] = item
    else:
        if SEVERITY_ORDER.get(severity, 0) > SEVERITY_ORDER.get(item.severity, 0):
            item.severity = severity
        if detail and detail[:160] not in item.detail:
            item.detail = (item.detail + "；" + detail)[:300]
        if suggestion and not item.suggestion:
            item.suggestion = suggestion[:240]
    item.count += 1
    if tool and tool not in item.tools:
        item.tools.append(tool)


def diagnose_slice(log_slice: LogSlice) -> list[Finding]:
    """确定性归因：只看切片里的结构化信号，不猜、不自行重查外部系统。"""
    found: dict[str, Finding] = {}
    optional_failures = 0

    for call in log_slice.model_calls or []:
        if call.get("ok", True):
            continue
        purpose = str(call.get("purpose") or "")
        if call.get("cancelled") or purpose in OPTIONAL_MODEL_PURPOSES:
            optional_failures += 1
            continue
        err = str(call.get("error") or call.get("error_type") or "模型调用失败")
        if is_billing_error(Exception(err)):
            _add_aggregated(
                found, "model_billing", "critical",
                "模型服务账户余额不足（402）", err,
                _ADVICE_BY_KIND["model_billing"],
                signature="model_billing")
        elif is_rate_limit(Exception(err)):
            _add_aggregated(
                found, "model_rate_limit", "warning",
                "模型调用触发限流（429）", err,
                _ADVICE_BY_KIND["model_rate_limit"],
                signature="model_rate_limit")
        else:
            _add_aggregated(
                found, "model_failure", "critical",
                f"模型调用失败（{purpose or 'chat'}）", err,
                _ADVICE_BY_KIND["model_failure"],
                signature=f"model_failure:{purpose or 'chat'}")

    if log_slice.model_error and not any(
            k in found for k in ("model_billing", "model_rate_limit", "model_failure")):
        err = str(log_slice.model_error)
        if is_billing_error(Exception(err)):
            _add_aggregated(found, "model_billing", "critical",
                            "模型服务账户余额不足（402）", err,
                            _ADVICE_BY_KIND["model_billing"],
                            signature="model_billing")
        elif is_rate_limit(Exception(err)):
            _add_aggregated(found, "model_rate_limit", "warning",
                            "模型调用触发限流（429）", err,
                            _ADVICE_BY_KIND["model_rate_limit"],
                            signature="model_rate_limit")
        else:
            _add_aggregated(found, "model_failure", "critical",
                            "本轮模型链路异常", err,
                            _ADVICE_BY_KIND["model_failure"],
                            signature="model_failure:answer")

    if log_slice.rate_limited and "model_rate_limit" not in found:
        _add_aggregated(found, "model_rate_limit", "warning",
                        "本轮触发模型限流", "request_traces.rate_limited=1",
                        _ADVICE_BY_KIND["model_rate_limit"])

    for loop in log_slice.tool_loops or []:
        if loop.get("status") != "error":
            continue
        tool = str(loop.get("tool") or "工具")
        kind_hint = str(loop.get("failure_kind") or "")
        reason = str(loop.get("failure_reason") or "")
        suggestion = str(loop.get("suggestion") or "")
        if kind_hint == "timeout" or "超时" in reason[:40]:
            _add_aggregated(
                found, "tool_timeout", "warning",
                f"工具调用超时（{tool}）", reason or suggestion,
                suggestion or _ADVICE_BY_KIND["tool_timeout"], tool=tool,
                signature=f"tool_timeout:{tool}")
            continue
        severity = "critical" if kind_hint in ("permission", "upstream", "render") else "warning"
        _add_aggregated(
            found, "tool_failure", severity,
            f"工具调用失败（{tool}）",
            (f"[{kind_hint}] " if kind_hint else "") + (reason or suggestion),
            suggestion or _ADVICE_BY_KIND["tool_failure"], tool=tool,
            signature=f"tool_failure:{tool}:{kind_hint or 'other'}")

    qc = log_slice.qc if isinstance(log_slice.qc, dict) else {}
    if qc and (qc.get("ok") is False or qc.get("blocked")):
        issues = qc.get("issues") if isinstance(qc.get("issues"), list) else []
        detail = "；".join(
            str(i.get("message") or "") for i in issues[:3] if isinstance(i, dict))
        _add_aggregated(
            found, "reply_qc_blocked", "critical",
            "回复质检未通过", detail or str(qc.get("summary") or ""),
            _ADVICE_BY_KIND["reply_qc_blocked"])

    gap_count = 0
    gap_detail: list[str] = []
    for ev in log_slice.events or []:
        name = str(ev.get("event") or "")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if name == "coverage.gap":
            gap_count += 1
            gaps = payload.get("gaps") if isinstance(payload.get("gaps"), list) else []
            for gap in gaps[:3]:
                if str(gap) and str(gap) not in gap_detail:
                    gap_detail.append(str(gap))
        elif name == "turn.budget_exhausted":
            _add_aggregated(
                found, "budget_exhausted", "warning",
                "处理时间预算耗尽", str(payload.get("reason") or ""),
                _ADVICE_BY_KIND["budget_exhausted"])
    if gap_count:
        item = Finding(
            kind="coverage_gap", severity="warning", summary="覆盖存在缺口",
            detail=("未覆盖：" + "、".join(gap_detail[:4])) if gap_detail else f"{gap_count} 次缺口事件",
            suggestion=_ADVICE_BY_KIND["coverage_gap"], count=gap_count)
        found["coverage_gap"] = item

    if log_slice.error:
        _add_aggregated(
            found, "turn_error", "critical", "回合执行异常",
            str(log_slice.error), _ADVICE_BY_KIND["turn_error"])

    if log_slice.has_answer_event and not str(log_slice.answer or "").strip():
        _add_aggregated(
            found, "empty_answer", "critical", "最终答复为空",
            "turn.answered 的 answer 为空", _ADVICE_BY_KIND["empty_answer"])

    if optional_failures and not found:
        found["optional_model_failure"] = Finding(
            kind="optional_model_failure", severity="info",
            summary="可选辅助模型调用失败/取消（已降级）",
            detail=f"{optional_failures} 次可选模型调用未完成，业务已按确定性降级",
            count=optional_failures)
    return sorted(found.values(), key=lambda f: -SEVERITY_ORDER.get(f.severity, 0))


def _primary_finding(findings: list[Finding]) -> Finding | None:
    active = [f for f in findings if f.severity in ("warning", "critical")]
    if not active:
        return None
    return max(active, key=lambda f: (SEVERITY_ORDER.get(f.severity, 0), f.count))


def plan_repairs(findings: list[Finding], recurrence: int = 1) -> RepairPlan:
    """确定性修复计划：动作只有安全白名单，模型不能新增动作。"""
    active = [f for f in findings if f.severity in ("warning", "critical")]
    if not active:
        return RepairPlan(
            primary_kind=findings[0].kind if findings else "",
            severity=_severity_max([f.severity for f in findings]),
            failure_kinds=[f.kind for f in findings],
            actions=[], root_cause="", advice="", findings=findings,
            recurrence=recurrence,
            signature=(findings[0].signature or findings[0].kind) if findings else "")
    primary = _primary_finding(active) or active[0]
    severity = _severity_max([f.severity for f in active])
    actions: list[str] = ["memory_episode"]
    specs = [_REPAIR_KINDS.get(f.kind, RepairKind("")) for f in active]
    if any(spec.learnable or f.suggestion
           for spec, f in zip(specs, active, strict=True)):
        actions.append("memory_procedure")
    escalate = (any(spec.escalate or f.severity == "critical"
                     for spec, f in zip(specs, active, strict=True))
                or recurrence >= SELF_REPAIR_RECURRENCE_THRESHOLD)
    if escalate:
        actions.append("escalate_admin")
    root_parts = [f"{f.summary}：{f.detail}" if f.detail else f.summary for f in active[:4]]
    advice_parts: list[str] = []
    for f in active[:4]:
        text = f.suggestion or _ADVICE_BY_KIND.get(f.kind, "")
        if text and text not in advice_parts:
            advice_parts.append(text)
    return RepairPlan(
        primary_kind=primary.kind,
        severity=severity,
        failure_kinds=list(dict.fromkeys(f.kind for f in active)),
        actions=actions,
        root_cause="；".join(root_parts)[:500],
        advice="；".join(advice_parts)[:500],
        findings=active,
        recurrence=int(recurrence),
        signature=primary.signature or primary.kind,
    )


def parse_model_reflection(content: Any) -> dict | None:
    """严格校验模型输出：只接受 root_cause/advice/severity，丢弃任何动作建议。"""
    text = str(content or "").strip()
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    root_cause = str(obj.get("root_cause") or "").strip()[:300]
    advice = str(obj.get("advice") or "").strip()[:300]
    severity = str(obj.get("severity") or "").strip().lower()
    if severity not in SEVERITY_ORDER:
        severity = ""
    if not root_cause and not advice:
        return None
    return {"root_cause": root_cause, "advice": advice, "severity": severity}


def model_reflection_allowed(findings: list[Finding]) -> bool:
    """是否允许调用模型反思：由失败类型登记表决定（余额不足/限流时不调用）。"""
    active = [f for f in findings if f.severity in ("warning", "critical")]
    if not active:
        return False
    return all(_REPAIR_KINDS.get(f.kind, RepairKind("")).model_reflection
               for f in active)


def _procedure_trigger(plan: RepairPlan, log_slice: LogSlice) -> str:
    first = plan.findings[0] if plan.findings else None
    if first and first.kind in ("tool_timeout", "tool_failure") and first.tools:
        return f"自我修复：{first.kind}（{'、'.join(first.tools[:2])}）"
    return f"自我修复：{plan.primary_kind or 'unknown'}"


def _procedure_rule(plan: RepairPlan, advice: str) -> str:
    rule = advice or plan.advice
    if plan.root_cause:
        rule = f"{rule}（依据：{plan.root_cause[:120]}）"
    return rule[:500]


def _emit_repair_event(ctx_trace_id: str, event: str, **payload: Any) -> None:
    try:
        from app.agent_core import journal
        tokens = journal.set_context(trace_id=ctx_trace_id)
        try:
            journal.emit(event, **payload)
        finally:
            journal.reset_context(tokens)
    except Exception:
        pass


def _apply_memory_actions(plan: RepairPlan, log_slice: LogSlice,
                          memory_store: Any) -> tuple[list[str], list[str]]:
    """写回分层记忆的只有确定性计划结论（plan.root_cause / plan.advice）。

    模型反思是只读日志的可选补充，不进入记忆规则、动作或答复（防止不可信文本
    进入后续回答 prompt）；因此这里不需要任何关键词黑名单过滤。
    """
    applied: list[str] = []
    errors: list[str] = []
    namespace = str(log_slice.chat_id or "").strip()
    if memory_store is None or not namespace:
        return applied, ["memory_store_or_namespace_missing"] if (
            "memory_procedure" in plan.actions or "memory_episode" in plan.actions) else errors
    if "memory_procedure" in plan.actions:
        try:
            rule = _procedure_rule(plan, plan.advice)
            if rule:
                memory_store.save_procedure(
                    namespace,
                    _procedure_trigger(plan, log_slice),
                    rule,
                    evidence_refs=[log_slice.trace_id],
                    source_kind="self_repair",
                    salience=0.55,
                    actor="self_repair",
                )
                applied.append("memory_procedure")
        except Exception as exc:
            errors.append(f"memory_procedure:{type(exc).__name__}")
    if "memory_episode" in plan.actions:
        try:
            summary = (f"【自我修复】{plan.root_cause or plan.primary_kind}"
                       f"（轨迹 {log_slice.trace_id[:12]}）")
            memory_store.save_episode(
                namespace,
                "repair",
                summary[:500],
                detail={
                    "trace_id": log_slice.trace_id,
                    "primary_kind": plan.primary_kind,
                    "failure_kinds": list(plan.failure_kinds),
                    "actions": list(plan.actions),
                    "root_cause": plan.root_cause[:300],
                    "advice": plan.advice[:300],
                },
                evidence_refs=[log_slice.trace_id],
                salience=0.65,
                actor="self_repair",
                source_ref=log_slice.trace_id,
            )
            applied.append("memory_episode")
        except Exception as exc:
            errors.append(f"memory_episode:{type(exc).__name__}")
    return applied, errors


async def _run_reflector(reflector: Callable | None, log_slice: LogSlice,
                         findings: list[Finding]) -> dict | None:
    if reflector is None:
        return None
    try:
        result = reflector(log_slice, findings)
        if inspect.isawaitable(result):
            result = await asyncio.wait_for(result, timeout=SELF_REPAIR_MODEL_TIMEOUT + 1)
        if isinstance(result, str):
            return parse_model_reflection(result)
        if isinstance(result, dict):
            # 可注入模型同样只接受白名单字段，其余键（动作/指令）全部丢弃。
            return parse_model_reflection(json.dumps(result, ensure_ascii=False))
        return None
    except Exception as exc:
        print(f"[SELF-REPAIR] 模型反思不可用（可选环节，按确定性规则继续）: "
              f"{type(exc).__name__}: {str(exc)[:80]}")
        return None


async def _repair_diagnosed(log_slice: LogSlice, findings: list[Finding], *,
                            store: RepairStore,
                            memory_store: Any = None,
                            reflector: Callable | None = None,
                            now: datetime | None = None,
                            allow_model: bool = True,
                            model_state: dict | None = None) -> dict | None:
    """消费已诊断 findings 落修复；没有可修复问题时返回 None。"""
    active = [f for f in findings if f.severity in ("warning", "critical")]
    if not active:
        return None
    plan = plan_repairs(findings)
    current = now or datetime.now()
    since_ts = (current - timedelta(minutes=SELF_REPAIR_RECURRENCE_WINDOW_MIN)).isoformat(
        timespec="seconds")
    recurrence = 1 + store.count_recent_signature(
        plan.signature, since_ts, exclude_trace=log_slice.trace_id)
    if recurrence >= SELF_REPAIR_RECURRENCE_THRESHOLD:
        plan.recurrence = recurrence
        if "escalate_admin" not in plan.actions:
            plan.actions.append("escalate_admin")

    reflection = None
    used_model = False
    if (allow_model and reflector is not None and model_reflection_allowed(findings)
            and (model_state is None or model_state.get("used", 0) < SELF_REPAIR_MODEL_MAX_CALLS)):
        if model_state is not None:
            model_state["used"] = int(model_state.get("used", 0)) + 1
        reflection = await _run_reflector(reflector, log_slice, findings)
        used_model = bool(reflection)

    # 行为边界：修复结论（advice/root_cause）只取确定性归因；模型反思仅作为
    # 台账里的审计补充（evidence.model_reflection），不参与记忆写入/动作/答复。
    advice = plan.advice
    root_cause = plan.root_cause
    model_reflection = ({
        "root_cause": str(reflection.get("root_cause") or "")[:300],
        "advice": str(reflection.get("advice") or "")[:300],
        "severity": str(reflection.get("severity") or ""),
    } if reflection else {})

    applied, memory_errors = _apply_memory_actions(plan, log_slice, memory_store)
    actions = list(applied)
    if "escalate_admin" in plan.actions:
        actions.append("escalate_admin")
    status = "escalated" if "escalate_admin" in actions else (
        "applied" if applied else "recorded")
    summary = (f"{plan.primary_kind}：" + (root_cause or advice or "已记录修复"))
    repair = {
        "ts": current.isoformat(timespec="seconds"),
        "trace_id": log_slice.trace_id,
        "namespace": str(log_slice.chat_id or ""),
        "status": status,
        "severity": plan.severity,
        "primary_kind": plan.primary_kind,
        "failure_kinds": list(plan.failure_kinds),
        "actions": actions,
        "root_cause": root_cause,
        "advice": advice,
        "model_used": used_model,
        "recurrence": recurrence,
        "signature": plan.signature,
        "summary": summary[:500],
        "evidence": {
            "findings": [f.to_dict() for f in findings],
            "planned_actions": list(plan.actions),
            "memory_errors": memory_errors,
            "model_reflection": model_reflection,
            "tool_loops": [
                {k: v for k, v in loop.items()
                 if k in ("index", "tool", "status", "failure_kind",
                          "failure_reason", "suggestion")}
                for loop in (log_slice.tool_loops or []) if loop.get("status") == "error"
            ][:8],
            "reply_qc": {
                "ok": log_slice.qc.get("ok"),
                "summary": str(log_slice.qc.get("summary") or "")[:200],
            } if log_slice.qc else {},
            "redaction_count": log_slice.redaction_count,
            "slice_truncated": log_slice.truncated,
            "slice_events": len(log_slice.events),
        },
    }
    store.record(repair)
    _emit_repair_event(
        log_slice.trace_id, "self_repair.completed",
        trace_id=log_slice.trace_id,
        status=status,
        severity=plan.severity,
        primary_kind=plan.primary_kind,
        failure_kinds=list(plan.failure_kinds),
        actions=list(actions),
        model_used=used_model,
        recurrence=recurrence,
        root_cause=root_cause[:240],
        advice=advice[:240],
        summary=summary[:240],
        redaction_count=log_slice.redaction_count,
        slice_truncated=log_slice.truncated,
    )
    return repair


async def repair_slice(log_slice: LogSlice, *, store: RepairStore,
                       memory_store: Any = None, reflector: Callable | None = None,
                       now: datetime | None = None, allow_model: bool = True,
                       model_state: dict | None = None) -> dict | None:
    """对单个切片做诊断并落修复；没有可修复问题时返回 None。"""
    return await _repair_diagnosed(
        log_slice, diagnose_slice(log_slice), store=store,
        memory_store=memory_store, reflector=reflector, now=now,
        allow_model=allow_model, model_state=model_state)


async def repair_trace(trace_id: str, *, log_db_path: str | Path | None = None,
                       store: RepairStore | None = None,
                       memory_store: Any = None,
                       reflector: Callable | None = None,
                       allow_model: bool = True) -> dict | None:
    """手动修复单条 trace（CLI/运维用）。"""
    store = store or RepairStore()
    log_slice = build_log_slice(trace_id, log_db_path)
    if log_slice is None:
        return None
    existing = store.get(trace_id)
    if existing:
        return existing
    model_state = {"used": 0}
    return await repair_slice(
        log_slice, store=store, memory_store=memory_store,
        reflector=reflector, allow_model=allow_model, model_state=model_state)


def _recent_trace_rows(log_db_path: str | Path | None, after_id: int,
                       limit: int) -> tuple[list[tuple[int, str]], int]:
    path = Path(log_db_path) if log_db_path else (
        Path(os.getenv("AGENT_LOG_DB", "").strip()) if os.getenv("AGENT_LOG_DB", "").strip()
        else state_path("agent_logs.sqlite", "AGENT_LOG_DB"))
    if not path.exists():
        return [], 0
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return [], 0
    try:
        try:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS m FROM request_traces").fetchone()
            max_id = int(max_row["m"] if max_row else 0)
            if after_id <= 0:
                # 首次运行从最近 50 条开始补扫（之后按 limit 分批追赶），
                # 避免首次启动把历史库里成千上万条旧 trace 都写进修复台账。
                after_id = max(0, max_id - 50)
            rows = conn.execute(
                "SELECT id, trace_id FROM request_traces WHERE id > ?"
                " ORDER BY id ASC LIMIT ?", (after_id, max(1, int(limit)))).fetchall()
        except sqlite3.Error:
            return [], max_id if 'max_id' in locals() else 0
        return [(int(r["id"]), str(r["trace_id"] or "")) for r in rows], max_id
    finally:
        conn.close()


async def scan_and_repair(*, log_db_path: str | Path | None = None,
                          repair_db_path: str | Path | None = None,
                          store: RepairStore | None = None,
                          memory_store: Any = None,
                          reflector: Callable | None = None,
                          max_traces: int | None = None,
                          allow_model: bool | None = None,
                          now: datetime | None = None) -> dict:
    """扫描新的失败 trace → 切片 → 诊断 → 安全修复。返回可审计报告。"""
    store = store or RepairStore(repair_db_path)
    limit = max(1, min(100, int(max_traces or SELF_REPAIR_MAX_TRACES)))
    watermark = store.get_meta("last_trace_row_id", "0")
    try:
        after_id = int(watermark or 0)
    except ValueError:
        after_id = 0
    rows, _max_id = _recent_trace_rows(log_db_path, after_id, limit)
    report = {
        "scanned": 0, "clean": 0, "ignored": 0, "repaired": 0,
        "escalated": 0, "errors": 0, "model_calls": 0,
        "watermark_before": after_id, "watermark_after": after_id,
    }
    if not rows:
        return report
    use_model = SELF_REPAIR_MODEL if allow_model is None else bool(allow_model)
    model_state = {"used": 0}
    last_id = after_id
    for row_id, trace_id in rows:
        report["scanned"] += 1
        try:
            log_slice = build_log_slice(trace_id, log_db_path)
            if log_slice is None:
                report["clean"] += 1
                last_id = row_id
                continue
            findings = diagnose_slice(log_slice)
            if not findings:
                report["clean"] += 1
                last_id = row_id
                continue
            if not any(f.severity in ("warning", "critical") for f in findings):
                report["ignored"] += 1
                last_id = row_id
                continue
            existing = store.get(trace_id)
            if existing:
                last_id = row_id
                continue
            repair = await _repair_diagnosed(
                log_slice, findings, store=store, memory_store=memory_store,
                reflector=reflector if use_model else None,
                now=now, allow_model=use_model, model_state=model_state)
            if repair is None:
                report["ignored"] += 1
                last_id = row_id
                continue
            report["repaired"] += 1
            if repair.get("status") == "escalated":
                report["escalated"] += 1
            last_id = row_id
        except Exception as exc:
            # 水位线停在失败 trace 之前：下一轮重试，但不阻塞退出（避免死循环等待）。
            report["errors"] += 1
            print(f"[SELF-REPAIR] trace {trace_id} 处理失败: {type(exc).__name__}: {exc}")
            break
    report["model_calls"] = int(model_state.get("used", 0))
    report["watermark_after"] = last_id
    if last_id != after_id:
        store.set_meta("last_trace_row_id", str(last_id))
    return report


# ---------- 可选有界模型反思 ----------
_REFLECT_CLIENT = None


def _get_reflect_client():
    global _REFLECT_CLIENT
    if _REFLECT_CLIENT is None:
        from app.integrations.model_gateway import ModelClient
        _REFLECT_CLIENT = ModelClient()
    return _REFLECT_CLIENT


async def default_reflector(log_slice: LogSlice, findings: list[Finding]) -> dict | None:
    """有界模型反思：只读切片，限时/限量，失败返回 None（可选模型调用）。"""
    if not model_reflection_allowed(findings):
        return None
    client = _get_reflect_client()
    if client is None or not getattr(client, "configured", False):
        return None
    from app.integrations.model_gateway import primary_model, purpose_scope

    prompt = log_slice.to_prompt()
    issues = json.dumps([f.to_dict() for f in findings[:6]], ensure_ascii=False)
    user = f"已识别问题（确定性）：{issues}\n日志切片：\n{prompt}"
    try:
        with purpose_scope("self_repair"):
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=primary_model(),
                    messages=[
                        {"role": "system", "content": SELF_REPAIR_SYSTEM_PROMPT},
                        {"role": "user", "content": user},
                    ],
                    max_tokens=420, temperature=0.1,
                ),
                timeout=SELF_REPAIR_MODEL_TIMEOUT)
        content = resp.choices[0].message.content or ""
        parsed = parse_model_reflection(content)
        if parsed:
            return parsed
        if str(content).strip():
            print(f"[SELF-REPAIR] 模型反思输出无法解析（可选，按确定性规则继续）: "
                  f"{str(content)[:80]}")
    except Exception as exc:
        # 可选模型调用：失败不触发用户可见模型异常；model_gateway 已记 model.called。
        print(f"[SELF-REPAIR] 模型反思失败（可选，按确定性规则继续）: "
              f"{type(exc).__name__}: {str(exc)[:80]}")
    return None


# ---------- 后台周期扫描 ----------
_LOOP_STORE: RepairStore | None = None
_LOOP_MEMORY_STORE: Any = None


def _loop_memory_store():
    """与 reply_bot.get_memory() 同一路径（MEMORY_DB_PATH / state_path）。"""
    global _LOOP_MEMORY_STORE
    if _LOOP_MEMORY_STORE is None:
        from app.memory.memory_store import MemoryStore
        path = (os.getenv("MEMORY_DB_PATH", "").strip()
                or str(state_path("memory.sqlite", "MEMORY_DB_PATH")))
        _LOOP_MEMORY_STORE = MemoryStore(path)
    return _LOOP_MEMORY_STORE


async def self_repair_loop() -> None:
    """后台常驻：周期扫描新 trace 并做安全修复。异常不外抛，下一轮继续。"""
    await asyncio.sleep(min(15, SELF_REPAIR_INTERVAL))
    while True:
        started = time.monotonic()
        try:
            store = RepairStore()
            memory = _loop_memory_store()
            reflector = default_reflector if SELF_REPAIR_MODEL else None
            report = await scan_and_repair(
                store=store, memory_store=memory, reflector=reflector,
                max_traces=SELF_REPAIR_MAX_TRACES, allow_model=SELF_REPAIR_MODEL)
            if report.get("repaired"):
                print(f"[SELF-REPAIR] 本轮修复 {report['repaired']} 条"
                      f"（异常 {report['errors']}，升级管理员 {report['escalated']}，"
                      f"模型反思 {report['model_calls']} 次）")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[SELF-REPAIR] 扫描失败: {type(exc).__name__}: {str(exc)[:120]}")
        waited = time.monotonic() - started
        await asyncio.sleep(max(5.0, SELF_REPAIR_INTERVAL - waited))


# ---------- CLI ----------
def _cli_memory_store():
    return _loop_memory_store()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="基于日志切片的 Agent 自我修复")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "status"])
    parser.add_argument("--once", action="store_true", help="执行一轮扫描后退出")
    parser.add_argument("--trace", default="", help="只修复指定 trace_id")
    parser.add_argument("--limit", type=int, default=SELF_REPAIR_MAX_TRACES)
    parser.add_argument("--no-model", action="store_true", help="只跑确定性修复")
    parser.add_argument("--no-memory", action="store_true", help="不写分层记忆")
    parser.add_argument("--db", default="", help="覆盖 agent_logs.sqlite 路径")
    parser.add_argument("--repair-db", default="", help="覆盖 self_repair.sqlite 路径")
    args = parser.parse_args(argv)
    store = RepairStore(args.repair_db or None)
    if args.command == "status":
        rows = store.list_recent(limit=max(1, min(args.limit, 200)))
        for row in rows:
            print(json.dumps({
                "trace_id": row.get("trace_id"),
                "ts": row.get("ts"),
                "status": row.get("status"),
                "severity": row.get("severity"),
                "primary_kind": row.get("primary_kind"),
                "actions": row.get("actions"),
                "model_used": row.get("model_used"),
                "summary": row.get("summary"),
            }, ensure_ascii=False))
        print(f"[SELF-REPAIR] 共 {len(rows)} 条修复记录")
        return 0
    memory_store = None if args.no_memory else _cli_memory_store()
    reflector = None if args.no_model else default_reflector
    if args.trace:
        repair = asyncio.run(repair_trace(
            args.trace, log_db_path=args.db or None, store=store,
            memory_store=memory_store, reflector=reflector,
            allow_model=not args.no_model))
        print(json.dumps(repair or {"trace_id": args.trace, "status": "no_action"},
                         ensure_ascii=False))
        return 0
    report = asyncio.run(scan_and_repair(
        log_db_path=args.db or None, store=store, memory_store=memory_store,
        reflector=reflector, max_traces=args.limit,
        allow_model=not args.no_model))
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "Finding", "RepairPlan", "RepairKind", "KIND_LABELS",
    "diagnose_slice", "plan_repairs",
    "parse_model_reflection", "model_reflection_allowed", "repair_slice",
    "repair_trace", "scan_and_repair", "default_reflector",
    "self_repair_loop", "main",
    "SELF_REPAIR_ENABLED", "SELF_REPAIR_MODEL", "SELF_REPAIR_INTERVAL",
    "SAFE_ACTIONS", "SELF_REPAIR_SYSTEM_PROMPT",
]
