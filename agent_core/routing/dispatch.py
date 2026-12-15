# -*- coding: utf-8 -*-
"""路由层：把结构化意图映射到处理器，不解释用户原文。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from collections.abc import Awaitable, Callable

Handler = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class DispatchResult:
    tag: str
    answer: str


class IntentDispatcher:
    def __init__(
        self,
        routes: dict[str, tuple[str, Handler]],
        group_owner_handler: Handler,
        relationship_handler: Handler,
    ):
        self.routes = routes
        self.group_owner_handler = group_owner_handler
        self.relationship_handler = relationship_handler

    async def dispatch(
        self, intent: dict, chat_id: str, sender: str, question: str,
        sender_id: str, deadline: float | None = None, admin: bool | None = None,
    ) -> tuple[str, str]:
        route = self.routes.get(intent.get("intent") or "")
        if not route:
            return "", None
        tag, handler = route
        args = (chat_id, sender, question, deadline, sender_id)
        slots = dict(intent.get("slots") or {}, answer_shape=intent.get("answer_shape", "text"))
        if tag == "GROUP-MEMBERS":
            return tag, await handler(*args, slots=slots)
        if tag == "RELATION":
            return tag, await handler(*args, slots=slots, admin=admin)
        if tag == "LEADER":
            return tag, await handler(*args, slots=slots)
        if str(slots.get("target") or slots.get("target_ref") or "").strip() == "群主":
            owner_answer = await self.group_owner_handler(chat_id, question, slots=slots)
            if owner_answer:
                return "GROUP-OWNER", owner_answer
        if tag == "PROFILE" and (slots.get("target_ref") or slots.get("person")):
            relation_answer = await self.relationship_handler(*args, slots=slots, admin=admin)
            if relation_answer:
                return "RELATION", relation_answer
            return tag, await handler(*args, admin=admin, slots=slots)
        if tag == "PROFILE":
            return tag, await handler(*args, admin=admin, slots=slots)
        if tag == "SELF":
            return tag, await handler(*args, slots=slots)
        if tag in ("ROLE", "DEPT", "EXEC", "CONTACT", "DOC", "WORK-CHAT"):
            return tag, await handler(*args, slots=slots)
        return tag, await handler(*args)
