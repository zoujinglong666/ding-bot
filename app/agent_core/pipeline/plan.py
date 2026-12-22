# -*- coding: utf-8 -*-
"""计划裁决：已确定意图上，哪些确定性快路径允许执行。

唯一裁决点仍是 `app.agent_core.fast_path.model_allows_fast_path`（I5）；
本模块只负责**顺序**与**集合**，不再复制任何关键词/来源判断。
新增快路径必须同时登记到 `FAST_PATHS` 与本表的顺序里，否则不会被执行。
"""
from __future__ import annotations

from app.agent_core.fast_path import model_allows_fast_path

# 顺序即优先级，与主链原有的排列保持一致：
# 精确的链接/群主查询在前，构建与统计类在后。
# pipeline_log 与 pipeline_status 是两条独立的只读查询：
# 「看构建日志」和「构建现在什么状态」是两种问题形态，
# 各自一条门禁，不在一条快路径内部再判「到底是哪一种」。
FAST_PATH_ORDER: tuple[str, ...] = (
    "product_link",
    "group_owner",
    "unspoken",
    "pipeline_log",
    "pipeline_status",
    "build",
    "redpacket",
    "whole_org",
    "top_leader",
)


def eligible_fast_paths(
    intent: dict | None, scope: str = "", question: str = "",
) -> tuple[str, ...]:
    """返回本轮允许执行的快路径名（稳定顺序）。

    只做过滤，不执行；执行由 `reply_bot._stage_plan` 按返回顺序进行。
    """
    return tuple(
        name for name in FAST_PATH_ORDER
        if model_allows_fast_path(name, intent, scope, question)
    )
