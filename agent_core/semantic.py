# -*- coding: utf-8 -*-
"""语义决策解析：模型优先，规则只提供先验与审计线索。"""
from __future__ import annotations

from dataclasses import dataclass, field

from agent_core.intent_source import is_trusted_source
from agent_core.rules import rule_hits

_MODEL_PERSON_INTENTS = {
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
}
_RULE_INTENT_PRIORITY = [
    ("roleplay_compare", "chitchat"),
    ("other_bot_model", "general"),
    ("multi_image", "action"),
    ("mention_question", "chat_ranking"),
    ("v2_build_start", "build_troubleshoot"),
    ("chat_correction", "followup"),
    ("task_followup", "followup"),
    ("task_new", "general"),
]


@dataclass
class SemanticDecision:
    intent: str
    confidence: float = 0.5
    source: str = "rule-prior"
    object_ref: dict | None = None
    constraints: dict = field(default_factory=dict)
    rule_hits: list[str] = field(default_factory=list)

    @classmethod
    def from_intent_result(cls, result: dict | None,
                           hits: list[str] | None = None) -> "SemanticDecision":
        data = result or {}
        return cls(
            intent=str(data.get("intent") or "general"),
            confidence=float(data.get("confidence") or 0.0),
            source=str(data.get("source") or "unknown"),
            object_ref=dict(data.get("object_ref") or {}) or None,
            constraints=dict(data.get("constraints") or {}),
            rule_hits=list(hits or []),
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


def infer_intent_from_rules(hits: list[str]) -> str:
    """仅在模型不可用时给一个低置信先验，不直接作为最终事实判断。"""
    for name, intent in _RULE_INTENT_PRIORITY:
        if name in hits:
            return intent
    return "general"


def resolve_semantic(question: str, intent_result: dict | None = None) -> SemanticDecision:
    """同步版：主链路已有意图识别结果时直接转换，不再重复调模型。"""
    hits = rule_hits(question)
    if intent_result and is_trusted_source(intent_result.get("source")):
        return SemanticDecision.from_intent_result(intent_result, hits)
    return SemanticDecision(
        intent=infer_intent_from_rules(hits),
        confidence=0.45,
        source="rule-prior",
        rule_hits=hits,
    )
