# -*- coding: utf-8 -*-
"""通用证据校验器：回答里的编号/提交/证据引用必须来自工具结果。

这是事实门禁的通用层；人员字段仍由 tool_evidence.verify_grounding 负责。
"""
from __future__ import annotations

import re

_BUILD_RE = re.compile(r"#(\d{2,})")
_COMMIT_RE = re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b")
_EVIDENCE_RE = re.compile(r"\b(E\d+)\b")


def _evidence_text(observations: list[dict]) -> str:
    parts: list[str] = []
    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        parts.append(str(obs.get("result") or ""))
        if obs.get("evidence_id"):
            parts.append(str(obs["evidence_id"]))
    return "\n".join(parts)


def verify_answer_evidence(answer: str, observations: list[dict]) -> list[str]:
    """返回无证据支持的断言列表；空列表表示通过。"""
    text = str(answer or "")
    evidence = _evidence_text(observations)
    violations: list[str] = []
    for number in sorted(set(_BUILD_RE.findall(text))):
        if number not in evidence:
            violations.append(f"构建号 #{number} 无证据")
    for commit in sorted(set(_COMMIT_RE.findall(text))):
        if commit not in evidence:
            violations.append(f"提交 {commit} 无证据")
    for eid in sorted(set(_EVIDENCE_RE.findall(text))):
        if eid not in evidence:
            violations.append(f"证据 {eid} 无证据")
    return violations


def redact_unsupported(answer: str, violations: list[str]) -> str:
    """隐去无证据编号，并附短提示；避免直接删除整句造成语义断裂。"""
    result = str(answer or "")
    for violation in violations:
        number = re.search(r"#(\d+)", violation)
        if number and "构建号" in violation:
            result = result.replace(f"#{number.group(1)}", "#（未核验）")
            continue
        commit = re.search(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b", violation)
        if commit and "提交" in violation:
            result = result.replace(commit.group(0), "（提交号未核验）")
            continue
        eid = re.search(r"\b(E\d+)\b", violation)
        if eid and "证据" in violation:
            result = result.replace(eid.group(0), "（证据未核验）")
    return result + "\n\n（部分编号未在工具结果中核验，已隐去。）"
