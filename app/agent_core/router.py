# -*- coding: utf-8 -*-
"""策略路由：命中第一个 policy 即执行；未命中交回原意图链路。"""
from __future__ import annotations

from app.agent_core.semantic import SemanticDecision
from app.agent_core.spec import TaskSpec


class PolicyRouter:
    def __init__(self, policies: list, deps):
        self.policies = policies
        self.deps = deps

    async def handle(self, chat_id: str, sender: str, sender_id: str,
                     question: str, admin: bool,
                     semantic: SemanticDecision | None = None) -> tuple[str | None, TaskSpec | None]:
        ctx = {
            "chat_id": chat_id,
            "sender": sender,
            "sender_id": sender_id,
            "user_id": sender_id or sender,
            "admin": bool(admin),
            "semantic": semantic,
        }
        for policy in self.policies:
            spec = policy.match(question, ctx)
            if spec is None:
                continue
            answer = await policy.handle(spec, ctx)
            return answer, spec
        return None, None
