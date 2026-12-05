# -*- coding: utf-8 -*-
"""快路径门禁：只消费结构化语义，不解释用户原文。"""
from __future__ import annotations

from agent_core.intent_source import is_trusted_source

FAST_PATH_MODEL_INTENTS: dict[str, set[str]] = {
    "product_link": {"document_qa", "knowledge", "action", "general"},
    "group_owner": {"role_members", "person_profile", "general", "knowledge", "group_members"},
    "compound": {"action", "general"},
    "unspoken": {"unspoken"},
    "pipeline_log": {"action", "general", "knowledge", "build_troubleshoot"},
    "build": {"action", "general"},
    "redpacket": {"redpacket"},
    "whole_org": {"whole_org"},
    "top_leader": {"executives", "leader", "person_profile", "general"},
}

# 需要"基于真实数据解读"的意图不走固定模板快路径。
# unspoken（谁没发言）与"总结某人发言"同属群消息分析，靠意图标签区分不可靠：
# 2026-12-04 14:26 的误判就是把"总结赖福彬发言"判成 unspoken 后套群成员模板。
# 这类意图统一交给 planner + search_chat，让工具结果决定回答形态。
DISABLED_FAST_PATHS: frozenset[str] = frozenset({"unspoken"})

FAST_PATH_SCOPES: dict[str, set[str]] = {
    "product_link": {"external", "org"},
    "group_owner": {"group"},
    "compound": {"org", "group", "dept", "external"},
    "unspoken": {"group"},
    "pipeline_log": {"org", "external"},
    "build": {"org"},
    "redpacket": {"group"},
    "whole_org": {"org"},
    "top_leader": {"org"},
}


def model_allows_fast_path(
    name: str, intent_decision: dict | None, decision_scope: str = "",
) -> bool:
    if name in DISABLED_FAST_PATHS:
        return False
    if not intent_decision:
        return True
    # 可信来源（意图模型 / 向量路由层）必须过白名单；
    # 否则「今天谁发言最多」会被 redpacket 等快路径当成非模型结果无条件放行而答错。
    # 其余来源（rule-fallback / rate-limit 等）仍 fail-open，交由各自 handler 自行判断。
    if not is_trusted_source(intent_decision.get("source")):
        return True
    allowed = FAST_PATH_MODEL_INTENTS.get(name)
    if not allowed:
        return True
    if str(intent_decision.get("intent") or "") not in allowed:
        return False
    scope = (decision_scope or "").strip().lower()
    allowed_scopes = FAST_PATH_SCOPES.get(name)
    if scope and scope != "unknown" and allowed_scopes and scope not in allowed_scopes:
        return False
    return True


# 兼容旧模块内名称
_FAST_PATH_MODEL_INTENTS = FAST_PATH_MODEL_INTENTS
_FAST_PATH_SCOPES = FAST_PATH_SCOPES
_model_allows_fast_path = model_allows_fast_path
