# -*- coding: utf-8 -*-
"""运行时约束注入：把用户在任务中明确的限制保留下来并注入后续模型调用。

这些约束不是安全不变量的替代品；写操作仍必须过写网关。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from threading import RLock

_CONSTRAINT_RE = re.compile(
    r"(不要|别(?!忘)|禁止|必须|只能|保持|不改|不修改|不发群|私聊我|只发给我|"
    r"用中文|简洁|详细|只发|不要发|不要改)")
_SPLIT_RE = re.compile(r"(?<=[。！？；;\n])")


@dataclass
class RuntimeConstraint:
    text: str
    created_at: float
    source: str = "user"


class ConstraintStore:
    def __init__(self, ttl_seconds: int = 3600):
        self.ttl = ttl_seconds
        self._data: dict[tuple[str, str], list[RuntimeConstraint]] = {}
        self._lock = RLock()

    @staticmethod
    def extract(question: str) -> list[str]:
        found: list[str] = []
        for segment in _SPLIT_RE.split(str(question or "")):
            segment = segment.strip()[:160]
            match = _CONSTRAINT_RE.search(segment)
            if not match:
                continue
            # 去掉「别忘了刚才说的」这类前缀，让同一约束可去重
            key = segment[match.start():].strip()
            if key and key not in found:
                found.append(key)
        return found

    def add(self, chat_id: str, user_id: str, question: str) -> list[RuntimeConstraint]:
        key = (str(chat_id or ""), str(user_id or ""))
        now = time.time()
        with self._lock:
            items = [c for c in self._data.get(key, []) if now - c.created_at <= self.ttl]
            known = {c.text for c in items}
            for text in self.extract(question):
                if text not in known:
                    items.append(RuntimeConstraint(text=text, created_at=now))
                    known.add(text)
            self._data[key] = items[-12:]
            return list(self._data[key])

    def text(self, chat_id: str, user_id: str) -> str:
        key = (str(chat_id or ""), str(user_id or ""))
        now = time.time()
        with self._lock:
            items = [c for c in self._data.get(key, []) if now - c.created_at <= self.ttl]
        return "\n".join(f"- {c.text}" for c in items)

    def clear(self, chat_id: str, user_id: str) -> None:
        with self._lock:
            self._data.pop((str(chat_id or ""), str(user_id or "")), None)


RUNTIME_CONSTRAINTS = ConstraintStore()
