# -*- coding: utf-8 -*-
"""接入网关层：把不同入口归一为 RunRequest。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RunRequest:
    source: str
    payload: dict[str, object]
    actor: str = ""
    actor_id: str = ""
    session_id: str = ""
    authority: dict[str, object] = field(default_factory=dict)
    budget: dict[str, object] = field(default_factory=dict)
    trace_id: str = ""

    @classmethod
    def from_dingtalk_event(cls, evt: dict[str, object], question: str = "") -> "RunRequest":
        return cls(
            source="dingtalk_group",
            payload={"event": dict(evt or {}), "question": question},
            actor=str(evt.get("sender") or ""),
            actor_id=str(evt.get("sender_open_dingtalk_id") or ""),
            session_id=str(evt.get("conversation_id") or ""),
            authority={
                "is_admin": bool(evt.get("is_admin")),
            },
        )

    @classmethod
    def from_dm(cls, sender: str, sender_id: str, chat_id: str,
                question: str) -> "RunRequest":
        return cls(
            source="dingtalk_dm",
            payload={"question": question},
            actor=str(sender or ""),
            actor_id=str(sender_id or ""),
            session_id=str(chat_id or ""),
        )

    @classmethod
    def from_trigger(cls, source: str, payload: dict[str, object] | None = None,
                     session_id: str = "") -> "RunRequest":
        return cls(source=source, payload=dict(payload or {}), session_id=session_id)
