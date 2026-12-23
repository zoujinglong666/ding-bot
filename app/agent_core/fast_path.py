# -*- coding: utf-8 -*-
"""快路径门禁：只消费结构化语义，不解释用户原文。

设计约束（AGENTS.md I5「快路径不越权」）：
- 每条快路径的能力边界只在这里声明一次，handler 内部不再自带「要不要执行」的判断；
- 可信来源（意图模型 / 向量路由）走 intents + scopes 白名单；
- 不可信来源（rule-fallback / rate-limit / 无来源）默认 deny；
  只有两类可以放行：规则层能可靠识别的固定命令（allow），
  或原文必须出现明确特征才允许（pattern）。
- 每条快路径额外挂一个 guard（app.agent_core.fast_path_guards）：
  「这条快路径自己的准入条件」（要哪些槽位、是不是固定命令、问法形态对不对）。
  guard 的实现只有这一个调用点，就是下面的 `model_allows_fast_path`。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from app.agent_core.capabilities import fast_path_intents
from app.agent_core.fast_path_guards import (
    FastPathContext,
    LINK_REQUEST_RE,
    guard_build,
    guard_group_owner,
    guard_pipeline_log,
    guard_pipeline_status,
    guard_product_link,
    guard_redpacket,
    guard_top_leader,
    guard_unspoken,
    guard_whole_org,
)
from app.agent_core.intent_source import is_trusted_source


@dataclass(frozen=True)
class FastPathSpec:
    """一条快路径的完整能力声明。

    intents 由能力注册表派生（app.agent_core.capabilities）：
    「哪些能力能触发这条快路径」是能力自己的属性，写在能力声明里；
    这里只声明这条路径的**策略**（范围 scope、不可信来源口径 untrusted/pattern）
    与**准入条件**（guard）。
    """

    name: str
    intents: frozenset[str]
    scopes: frozenset[str]
    # deny  —— 不可信来源一律不允许（默认，最安全）
    # allow —— 允许（规则层能可靠识别的固定命令，如构建）
    # pattern + pattern —— 原文必须命中特征才允许（如提到红包、明确索取链接）
    untrusted: str = "deny"
    pattern: re.Pattern | None = None
    enabled: bool = True
    # 这条快路径自己的准入条件（槽位/固定命令/问法形态）；None = 不额外限制。
    # 实现见 app.agent_core.fast_path_guards，唯一调用点是 model_allows_fast_path。
    guard: Callable[[FastPathContext], bool] | None = None


# 产品链接：不可信来源要在原文命中「明确索取」特征才放行
# （「是什么/是多少」是定义型问题，不是索取链接；放进放行词会让「这个原型图是什么」
# 被答成产品链接清单）。词表在 fast_path_guards（门禁层的唯一出处）：
# guard_product_link 与这里的 pattern 共用同一份，不允许各写一份。
# 红包统计：原文必须提到红包（规则层从不产出 redpacket 意图，不能靠意图名兜底）
_RED_PACKET_RE = re.compile(r"(红包|red\s*packet)", re.I)


def _spec(name: str, scopes: frozenset[str], untrusted: str = "deny",
          pattern: re.Pattern | None = None, enabled: bool = True,
          guard: Callable[[FastPathContext], bool] | None = None) -> FastPathSpec:
    """快路径声明：能力归属来自注册表，这里只写策略与准入条件。"""
    return FastPathSpec(name=name, intents=fast_path_intents(name), scopes=scopes,
                         untrusted=untrusted, pattern=pattern, enabled=enabled,
                         guard=guard)


_SPECS: tuple[FastPathSpec, ...] = (
    _spec(
        "product_link",
        frozenset({"external", "org"}),
        untrusted="pattern", pattern=LINK_REQUEST_RE,
        guard=guard_product_link,
    ),
    _spec(
        "group_owner",
        frozenset({"group"}),
        guard=guard_group_owner,
    ),
    # unspoken（谁没发言）与「总结某人发言」同属群消息分析，靠意图标签区分不可靠，
    # 统一交给 planner + search_chat，由工具结果决定回答形态。
    _spec(
        "unspoken",
        frozenset({"group"}),
        enabled=False,
        guard=guard_unspoken,
    ),
    _spec(
        "pipeline_log",
        frozenset({"org", "external"}),
        guard=guard_pipeline_log,
    ),
    # 构建状态是另一条只读查询（与「看日志」不同的问题形态），单独成条，
    # 免得一条快路径内部再判「到底是问日志还是问状态」。
    _spec(
        "pipeline_status",
        frozenset({"org", "external"}),
        guard=guard_pipeline_status,
    ),
    # 构建是固定命令，规则层能可靠识别，模型不可用时也要能触发，因此允许不可信来源。
    _spec(
        "build",
        frozenset({"org"}),
        untrusted="allow",
        guard=guard_build,
    ),
    _spec(
        "redpacket",
        frozenset({"group"}),
        untrusted="pattern", pattern=_RED_PACKET_RE,
        guard=guard_redpacket,
    ),
    _spec(
        "whole_org",
        frozenset({"org"}),
        guard=guard_whole_org,
    ),
    # 一把手：handler 自身按结构化槽位 + 明确问法过滤，规则层可给出 leader/person_profile，
    # 允许不可信来源以免模型故障时完全失去「董事长是谁」这类固定问法。
    _spec(
        "top_leader",
        frozenset({"org"}),
        untrusted="allow",
        guard=guard_top_leader,
    ),
)

FAST_PATHS: dict[str, FastPathSpec] = {spec.name: spec for spec in _SPECS}

# 兼容旧模块内名称（只读视图，新代码请用 FAST_PATHS）
FAST_PATH_MODEL_INTENTS: dict[str, set[str]] = {
    spec.name: set(spec.intents) for spec in _SPECS}
FAST_PATH_SCOPES: dict[str, set[str]] = {
    spec.name: set(spec.scopes) for spec in _SPECS}
DISABLED_FAST_PATHS: frozenset[str] = frozenset(
    spec.name for spec in _SPECS if not spec.enabled)


def _untrusted_allowed(spec: FastPathSpec, question: str) -> bool:
    if spec.untrusted == "allow":
        return True
    if spec.untrusted == "pattern" and spec.pattern is not None:
        return bool(spec.pattern.search(str(question or "")))
    return False


def model_allows_fast_path(
    name: str, intent_decision: dict | None, decision_scope: str = "",
    question: str = "",
) -> bool:
    """这条快路径是否可以执行。

    唯一裁决点：handler 不再自带「要不要执行」的判断，只负责「怎么执行」。
    裁决顺序：
      1. 快路径本身启用 + 有意图决策（不知道自己在处理什么就不许抢答）；
      2. 决策没有要求澄清 / 弃权 / 是澄清合并后的复合诉求；
      3. 来源口径：可信走 intents + scopes 白名单；不可信默认 deny，
         只有固定命令（allow）或原文命中特征（pattern）才放行；
      4. 该快路径自己的准入条件（spec.guard：槽位、固定命令、问法形态）。
    question 仅用于不可信来源的原文特征校验与 guard 内部的确定性特征。
    """
    spec = FAST_PATHS.get(name)
    if spec is None or not spec.enabled:
        return False
    # 没有意图决策 = 不知道自己在处理什么，不允许确定性路径抢答；
    # 各 handler 的前置条件（slots/文本）只是第二道防线，不再是第一道。
    if not intent_decision:
        return False
    # 决策本身要求澄清、或已判定认不出来（弃权）时，任何确定性路径都不许抢答：
    # 「确认」「好的」这类应答句没有新诉求，快路径用 embedding 兜底去猜，
    # 会把无关的构建日志/名单当成答案（2026-12-15 私聊「确认」事故）。
    if (intent_decision.get("need_clarify")
            or intent_decision.get("clarify_question")
            or intent_decision.get("abstain_kind")):
        return False
    # 澄清合并后的问题是「原任务 + 用户补充」的复合诉求，单点快路径只懂其中
    # 一类，直接执行会丢掉原约束（2026-12-21 whole_org 答成 708 人）。
    # 统一交回规划器按完整问题取证（I2 覆盖必达 / I5 快路径不越权）。
    if intent_decision.get("_clarify_merged"):
        return False
    scope = (decision_scope or "").strip().lower()
    if not is_trusted_source(intent_decision.get("source")):
        # 不可信来源：默认 deny；allow / pattern 是仅有的两种放行口径。
        if not _untrusted_allowed(spec, question):
            return False
    else:
        if str(intent_decision.get("intent") or "") not in spec.intents:
            return False
        if scope and scope != "unknown" and spec.scopes and scope not in spec.scopes:
            return False
    # guard：这条快路径自己的准入条件（搬迁自 handler 内部的正则/槽位裁决）。
    # 门禁是唯一裁决点——handler 里不许再留第二份同类判断。
    if spec.guard is not None:
        ctx = FastPathContext(intent=intent_decision, scope=scope,
                              question=str(question or ""))
        if not spec.guard(ctx):
            return False
    return True


# 兼容旧模块内名称
_model_allows_fast_path = model_allows_fast_path
_FAST_PATH_MODEL_INTENTS = FAST_PATH_MODEL_INTENTS
_FAST_PATH_SCOPES = FAST_PATH_SCOPES
