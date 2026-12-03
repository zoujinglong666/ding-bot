# -*- coding: utf-8 -*-
"""语义规则降级：模型决策优先，正则只作为先验/兜底。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.policies import RoleplayComparePolicy  # noqa: E402
from agent_core.rules import describe, matches, rule_hits  # noqa: E402
from agent_core.semantic import SemanticDecision, resolve_semantic  # noqa: E402

ROLEPLAY_Q = "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁"


def test_rules_are_registered_with_layers():
    rules = describe()
    assert rules and all(r["category"] in {"prior", "exempt"} for r in rules)
    assert matches("fact_gate_exempt", ROLEPLAY_Q) is True
    assert "roleplay_compare" in rule_hits(ROLEPLAY_Q)


def test_model_decision_overrides_regex_for_fact_gate():
    model_person = {"source": "llm", "intent": "person_profile", "confidence": 0.9}
    model_chitchat = {"source": "llm", "intent": "chitchat", "confidence": 0.9}
    assert rb._is_person_fact_question(ROLEPLAY_Q, decision=model_person) is True
    assert rb._is_person_fact_question("张永帅是谁", decision=model_chitchat) is False
    assert rb._is_person_fact_question(ROLEPLAY_Q) is False


def test_resolve_semantic_prefers_model_and_falls_back_to_rules():
    decision = resolve_semantic(
        ROLEPLAY_Q, {"source": "llm", "intent": "chitchat", "confidence": 0.9})
    assert decision.is_model and decision.intent == "chitchat"
    assert "roleplay_compare" in decision.rule_hits

    fallback = resolve_semantic(ROLEPLAY_Q)
    assert fallback.source == "rule-prior" and fallback.intent == "chitchat"


def test_roleplay_policy_yields_to_model_person_fact():
    class Deps:
        _ask_text = staticmethod(lambda q: q)
        _ROLEPLAY_COMPARE_RE = re.compile("笑傲江湖")

    policy = RoleplayComparePolicy(Deps())
    semantic = SemanticDecision(intent="person_profile", source="llm", confidence=0.9)
    assert policy.match(ROLEPLAY_Q, {"semantic": semantic}) is None
    assert policy.match(ROLEPLAY_Q, {"semantic": None}) is not None
