# -*- coding: utf-8 -*-
"""Context Projection：每轮 Prompt 从 Journal/Decision/Memory/Skills 投影生成。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ContextBlock:
    name: str
    content: str
    source: str = ""
    priority: int = 0


class ContextBuilder:
    def __init__(self):
        self._blocks: list[ContextBlock] = []

    def add(self, name: str, content: str, source: str = "", priority: int = 0) -> "ContextBuilder":
        if content:
            self._blocks.append(ContextBlock(name, content, source, priority))
        return self

    def build(self, max_chars: int = 8000) -> str:
        parts = []
        used = 0
        for block in sorted(self._blocks, key=lambda b: (-b.priority, b.name)):
            text = f"### {block.name}\n{block.content}"
            if used + len(text) > max_chars:
                continue
            parts.append(text)
            used += len(text) + 2
        return "\n\n".join(parts)

    def sources(self) -> list[str]:
        return [b.source for b in self._blocks if b.source]


def project(question: str = "", recent: str = "", memory: str = "",
            skills: str = "", decision: dict | None = None,
            max_chars: int = 8000) -> tuple[str, list[str]]:
    decision = decision or {}
    builder = ContextBuilder()
    builder.add("当前问题", question, "gateway", 100)
    if decision:
        builder.add("意图裁决", str(decision), "intent_layer", 90)
    builder.add("近期上下文", recent, "journal", 60)
    builder.add("长期记忆", memory, "memory", 50)
    builder.add("可用技能", skills, "skill_registry", 40)
    return builder.build(max_chars), builder.sources()
