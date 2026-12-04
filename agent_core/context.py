# -*- coding: utf-8 -*-
"""Context Engineering：历史压缩与工具结果裁剪。

原则：近期原始交互保真，较早内容只保留约束、对象、证据、未决项和失败原因；
工具结果不把整套原文塞进模型上下文。
"""
from __future__ import annotations

import re

_SALIENT_RE = re.compile(
    r"(不要|别|必须|只能|保持|禁止|不修改|不发群|私聊|"
    r"未完成|未知|失败|超时|决定|选择|使用|"
    r"构建\s*#\d+|E\d+|提交\s*[0-9a-f]{7,12})", re.I)
_SPLIT_RE = re.compile(r"(?<=[。！？\n])")
_TOOL_META_RE = re.compile(r"^(?:\[工具结果|【结构化工具结果】|工具:|主体:|来源:|状态:)")


def compact_history(history: list[tuple[str, str]],
                    recent: int = 2, max_chars: int = 1400) -> str:
    rows = [(str(q or ""), str(a or "")) for q, a in (history or [])]
    if not rows:
        return ""
    parts: list[str] = []
    older = rows[:-recent] if recent > 0 else rows
    if older:
        salient: list[str] = []
        for question, answer in older:
            for text in (question, answer):
                for segment in _SPLIT_RE.split(str(text)):
                    segment = segment.strip()
                    if segment and segment not in salient and _SALIENT_RE.search(segment):
                        salient.append(segment[:160])
        if salient:
            parts.append("更早上下文摘要：\n"
                         + "\n".join(f"- {line}" for line in salient[:12]))
    for question, answer in rows[-recent:] if recent > 0 else []:
        parts.append(f"上一轮问：{question[:200]}\n上一轮答：{answer[:600]}")
    return "\n\n".join(parts)[:max_chars]


def prune_tool_result(text: str, max_chars: int = 2400) -> str:
    """去掉工具元信息行、重复行，并裁剪过长原文。

    800 字会把人员档案/群消息证据裁到只剩字段壳，模型据此误判「查不到」；
    2400 保留首尾完整信息，仍远低于单次模型上下文预算。
    """
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        if not line or _TOOL_META_RE.match(line):
            continue
        if line in lines:
            continue
        lines.append(line)
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined
    head = joined[:max_chars // 2]
    tail = joined[-(max_chars // 2):]
    return f"{head}\n…（中间已裁剪）…\n{tail}"
