# -*- coding: utf-8 -*-
"""回放/审计的统一结论类型。

只有一个形状：`code`（机器可读）、`severity`（blocking / warn）、`detail`（给人看）。
不让调用方各自拼字符串——否则「哪条算失败」又会散落成多份判断。
"""
from __future__ import annotations

from dataclasses import dataclass, field

BLOCKING = "blocking"
WARN = "warn"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str = BLOCKING
    detail: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def blocking(self) -> bool:
        return self.severity == BLOCKING

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity,
                "detail": self.detail, "extra": dict(self.extra)}

    def __str__(self) -> str:  # CLI 输出
        return f"[{self.severity}] {self.code}: {self.detail}"


def has_blocking(findings: list[Finding]) -> bool:
    return any(f.blocking for f in findings or [])
