# -*- coding: utf-8 -*-
"""统一任务表示：理解、门禁、执行、渲染只消费这一种结构。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TaskSpec:
    intent: str
    question: str = ""
    object_ref: dict | None = None
    constraints: dict = field(default_factory=dict)
    evidence_required: list[str] = field(default_factory=list)
    completion_condition: str = ""
    forbidden_actions: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "question": self.question,
            "object_ref": dict(self.object_ref or {}),
            "constraints": dict(self.constraints),
            "evidence_required": list(self.evidence_required),
            "completion_condition": self.completion_condition,
            "forbidden_actions": list(self.forbidden_actions),
        }
