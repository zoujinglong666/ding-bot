# -*- coding: utf-8 -*-
"""可信意图来源判定。

背景：意图模型（llm*）与向量路由层（vector*）都经过评测门槛
（向量层在 64 条黄金集上错误放行为 0），它们的意图必须按结构化语义裁决；
其余来源（rule-fallback / rate-limit / rule-prior）不可信，调用方各自
fail-open 到规则兜底。

此前三处（fast_path / semantic / agent_intent）各自硬编码
`source.startswith("llm")`，导致向量路由层命中时被当成「非模型结果」
而绕过白名单门禁——「今天谁发言最多」因此被 redpacket 快路径答成红包。
统一到这里，避免以后新增来源再次漏改。
"""
from __future__ import annotations

TRUSTED_PREFIXES = ("llm", "vector")


def is_trusted_source(source) -> bool:
    """来源是否可信到可以按结构化意图裁决。"""
    return str(source or "").startswith(TRUSTED_PREFIXES)
