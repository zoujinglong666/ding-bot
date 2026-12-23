# -*- coding: utf-8 -*-
"""差分：同一份录音、两段代码 → 结论必须逐字相同。

只比「对外可观测」的东西：发了什么（条数/内容/收件人）、调了哪些工具、有没有异常、
有没有录音里不存在的调用。内部实现（函数名、分支顺序）怎么改都无所谓——这正是
重构需要的自由度。
"""
from __future__ import annotations

from app.agent_core.replay.findings import BLOCKING, WARN, Finding, has_blocking

__all__ = ["diff_outcomes", "has_blocking", "Finding"]


def _sends(outcome) -> list[tuple[str, str]]:
    return [(str(s.get("chat_id") or ""), str(s.get("text") or ""))
            for s in (outcome.sends or [])]


def diff_outcomes(baseline, candidate) -> list[Finding]:
    findings: list[Finding] = []
    a, b = _sends(baseline), _sends(candidate)

    if len(a) != len(b):
        findings.append(Finding(
            "send_count_changed", BLOCKING,
            f"发送条数 {len(a)} -> {len(b)}", {"baseline": len(a), "candidate": len(b)}))
    # 长度可能不同（send_count_changed 已单独上报），这里只比对公共前缀 → strict=False
    for index, (left, right) in enumerate(zip(a, b, strict=False)):
        if left[0] != right[0]:
            findings.append(Finding(
                "chat_target_changed", BLOCKING,
                f"第 {index + 1} 条收件人 {left[0]} -> {right[0]}"))
        if left[1] != right[1]:
            findings.append(Finding(
                "answer_changed", BLOCKING,
                f"第 {index + 1} 条答复变了: {_clip(left[1])} -> {_clip(right[1])}",
                {"baseline": left[1], "candidate": right[1]}))

    tools_a = [str(t.get("tool") or "") for t in (baseline.tool_calls or [])]
    tools_b = [str(t.get("tool") or "") for t in (candidate.tool_calls or [])]
    if tools_a != tools_b:
        findings.append(Finding(
            "tool_calls_changed", BLOCKING,
            f"工具调用序列 {tools_a} -> {tools_b}"))

    if (baseline.error or "") != (candidate.error or ""):
        findings.append(Finding(
            "error_changed", BLOCKING,
            f"异常 {baseline.error or '-'} -> {candidate.error or '-'}"))

    if candidate.unmatched:
        findings.append(Finding(
            "unrecorded_interaction", BLOCKING,
            f"回放出现 {len(candidate.unmatched)} 次录音里没有的调用",
            {"unmatched": candidate.unmatched}))
    if candidate.drift:
        findings.append(Finding(
            "request_drift", WARN,
            f"{len(candidate.drift)} 次请求与录音不一致（提示词/参数可能被改过）",
            {"drift": candidate.drift}))

    if candidate.recorded_sends:
        recorded = [(s["chat_id"], s["text"]) for s in candidate.recorded_sends]
        if recorded != b:
            findings.append(Finding(
                "replay_mismatch", WARN,
                "回放产出的发送与录音当时不一致（录音可能来自旧代码或含外部状态）"))
    return findings


def _clip(text: str, limit: int = 60) -> str:
    value = str(text or "").replace("\n", " ")
    return value if len(value) <= limit else value[:limit] + "…"
