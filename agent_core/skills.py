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

    def describe(self) -> list[dict]:
        with self._lock:
            return [{"name": s.name, "intent": s.intent,
                     "description": s.description, "source": s.source}
                    for s in self._skills.values()]

    def brief(self) -> str:
        return "\n".join(f"- {s['name']}: {s['description']}" for s in self.describe())


SKILLS = SkillRegistry()
