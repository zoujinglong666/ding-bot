# -*- coding: utf-8 -*-
"""统一策略门禁：allow / ask / deny。安全不能靠 Prompt，必须由 Runtime 执行。"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable


@dataclass(frozen=True)
class PolicyDecision:
    decision: str
    reason: str
    message: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


Rule = Callable[[str, dict, dict], PolicyDecision | None]


class PolicyGate:
    """默认放行；规则逐步从散落的 if 判断迁移到这里。"""
    def __init__(self):
        self._rules: list[Rule] = []

    def register(self, rule: Rule) -> Rule:
        """同一规则不重复注册，避免热路径/reload 反复注册导致累积。"""
        if rule not in self._rules:
            self._rules.append(rule)
        return rule

    def evaluate(self, tool: str, args: dict | None = None,
                 ctx: dict | None = None) -> PolicyDecision:
        args = args or {}
        ctx = ctx or {}
        for rule in self._rules:
            verdict = rule(tool, args, ctx)
            if verdict is not None:
                return verdict
        return PolicyDecision("allow", "no matching rule")


def _context_denied(tool: str, args: dict, ctx: dict) -> PolicyDecision | None:
    """兼容旧链路：上游已判定拒绝时直接沿用。"""
    reason = str(ctx.get("policy_denied_reason") or "").strip()
    if reason:
        return PolicyDecision("deny", reason, reason)
    return None


def _bulk_write_guard(tool: str, args: dict, ctx: dict) -> PolicyDecision | None:
    """群发/全员写操作默认拒绝，除非上下文显式授权。"""
    bulk = any(key in args for key in ("all_members", "broadcast", "everyone"))
    if not bulk or ctx.get("bulk_write_allowed"):
        return None
    msg = "该操作会群发/影响全员，已按安全策略拒绝。"
    return PolicyDecision("deny", "bulk_write_requires_authorization", msg)


POLICY_GATE = PolicyGate()
POLICY_GATE.register(_context_denied)
POLICY_GATE.register(_bulk_write_guard)
