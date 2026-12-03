# -*- coding: utf-8 -*-
"""工具结果结构化契约。

现有工具返回人类可读文本；本模块提供适配层，把文本投影为带抽样元数据的
ToolResult，并强制渲染层在 truncated=true 时只能说「样本」，不能下全称结论。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_FAILURE_PREFIXES = (
    "工具执行", "工具未返回", "参数校验失败", "无法获取", "请提供", "查询失败",
    "群消息检索失败", "群成员查询失败", "文档搜索失败", "文档读取失败",
    "联系人查询失败", "没有找到", "未找到",
)
_TOTAL_RE = re.compile(r"共\s*(\d+)\s*条")
_SAMPLED_LINE_RE = re.compile(r"原文：")


@dataclass
class ToolResult:
    tool: str
    ok: bool
    data: Any = None
    total: int | None = None
    sampled: int | None = None
    truncated: bool = False
    evidence_id: str | None = None
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    @classmethod
    def from_legacy(cls, tool: str, text: str,
                    evidence_id: str | None = None) -> "ToolResult":
        """把现有工具的文本结果适配成结构化结果，不改工具返回类型。"""
        raw = str(text or "")
        ok = not raw.startswith(_FAILURE_PREFIXES)
        total_match = _TOTAL_RE.search(raw)
        total = int(total_match.group(1)) if total_match else None
        sampled = len(_SAMPLED_LINE_RE.findall(raw)) or None
        truncated = bool(
            (total and sampled and sampled < total)
            or re.search(r"(截断|只返回|最近\s*\d+\s*条)", raw))
        return cls(
            tool=tool, ok=ok, data=raw, total=total, sampled=sampled,
            truncated=truncated, evidence_id=evidence_id,
            error=None if ok else raw[:200],
        )

    def scope_text(self, days: int | None = None) -> str:
        prefix = f"最近 {days} 天、" if days else ""
        if self.truncated and self.sampled and self.total:
            return f"{prefix}工具返回 {self.sampled} / {self.total} 条样本"
        if self.sampled:
            return f"{prefix}工具返回 {self.sampled} 条消息"
        return f"{prefix}工具返回的消息"


def safe_claim(result: ToolResult) -> str | None:
    """truncated 结果禁止全称否定；返回可直接使用的限定语。"""
    if not result.ok:
        return "这次工具没有返回可用数据，不能下结论。"
    if result.truncated:
        return "注意：工具只返回了样本，不能据此说「没有」或「全部」。"
    return None
