# -*- coding: utf-8 -*-
"""Skills 登记：每个 policy 是一个可复用技能，按需披露而非一次性塞满上下文。"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock


@dataclass(frozen=True)
class Skill:
    name: str
    intent: str
    description: str
    source: str = "policy"


class SkillRegistry:
    def __init__(self):
        self._skills: dict[str, Skill] = {}
        self._lock = RLock()

    def register(self, name: str, intent: str, description: str,
                 source: str = "policy") -> Skill:
        skill = Skill(name=name, intent=intent, description=description, source=source)
        with self._lock:
            self._skills[name] = skill
        return skill

    def get(self, name: str) -> Skill | None:
        with self._lock:
            return self._skills.get(name)

    def describe(self, name: str = "") -> list[dict]:
        """Level 2：命中技能后加载完整说明；不传名字则返回全部（兼容旧调用）。"""
        with self._lock:
            items = ([self._skills[name]] if name in self._skills
                     else list(self._skills.values()))
            return [{"name": s.name, "intent": s.intent,
                     "description": s.description, "source": s.source}
                    for s in items if s]

    def load(self, name: str) -> Skill | None:
        """Level 2/3 入口：按需加载单个技能。"""
        return self.get(name)

    def brief(self, names: list[str] | None = None) -> str:
        """Level 1：只披露名称与一句话描述，避免全量塞满上下文。"""
        with self._lock:
            items = ([self._skills[n] for n in names or () if n in self._skills]
                     if names else list(self._skills.values()))
            return "\n".join(f"- {s.name}: {s.description}" for s in items)


SKILLS = SkillRegistry()
