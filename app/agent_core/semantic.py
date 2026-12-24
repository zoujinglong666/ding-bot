# -*- coding: utf-8 -*-
"""语义决策解析：模型优先，规则只提供先验与审计线索。"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agent_core.intent_source import is_trusted_source

_MODEL_PERSON_INTENTS = {
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
}


@dataclass
class SemanticDecision:
    intent: str
    confidence: float = 0.5
    source: str = "rule-prior"
    object_ref: dict | None = None
    constraints: dict = field(default_factory=dict)
    rule_hits: list[str] = field(default_factory=list)
    # 模型结构化信号原样透传：快路径策略必须消费 content_need / plan，
    # 不能只看意图标签就抢答（2026-12-23 roleplay 劫持事实比较事故）。
    slots: dict = field(default_factory=dict)
    plan: list = field(default_factory=list)

    @classmethod
    def from_intent_result(cls, result: dict | None,
                           hits: list[str] | None = None) -> SemanticDecision:
        data = result or {}
        slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
        plan = data.get("plan") if isinstance(data.get("plan"), list) else []
        return cls(
            intent=str(data.get("intent") or "general"),
            confidence=float(data.get("confidence") or 0.0),
            source=str(data.get("source") or "unknown"),
            object_ref=dict(data.get("object_ref") or {}) or None,
            constraints=dict(data.get("constraints") or {}),
            rule_hits=list(hits or []),
            slots=dict(slots),
            plan=list(plan),
        )

    @property
    def is_model(self) -> bool:
        return is_trusted_source(self.source)

    @property
    def is_person_fact(self) -> bool:
        # 非可信来源（规则先验/兜底）的意图只是猜测，不能当作人员事实判定的依据；
        # 此前两个分支完全相同，等于把规则猜测当模型结论。
        if self.is_model:
            return self.intent in _MODEL_PERSON_INTENTS
        return False


def resolve_semantic(question: str, intent_result: dict | None = None) -> SemanticDecision:
    """同步版：主链路已有意图识别结果时直接转换，不再重复调模型。

    没有可信来源时不再用关键词规则猜意图：返回 general + rule-prior，
    由上层决定澄清或降级。规则先验不再参与业务判断。
    """
    if intent_result and is_trusted_source(intent_result.get("source")):
        return SemanticDecision.from_intent_result(intent_result, [])
    return SemanticDecision(
        intent="general",
        confidence=0.0,
        source="rule-prior",
        rule_hits=[],
    )
