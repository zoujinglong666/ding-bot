# -*- coding: utf-8 -*-
"""LangGraph 状态流：只包装有状态/有条件分支的流程。"""
from __future__ import annotations

from typing import Any, TypedDict
from collections.abc import Callable

from app.langchain_bridge.checkpoint import build_checkpointer


class BuildFlowState(TypedDict, total=False):
    payload: dict
    with_followup: bool
    first_result: Any
    follow_result: Any
    thread_id: str


def build_v2_build_graph(start_fn: Callable, follow_fn: Callable,
                         with_checkpointer: bool = True):
    """节点函数仍调用现有 v2_build_flow 逻辑，图只负责编排与状态游标。"""
    from langgraph.graph import END, START, StateGraph

    async def start_node(state: BuildFlowState) -> dict:
        return {"first_result": await start_fn(state["payload"])}

    async def follow_node(state: BuildFlowState) -> dict:
        return {"follow_result": await follow_fn(state["payload"])}

    def route(state: BuildFlowState) -> str:
        # 追问轮不能再跑一次 start：否则会重复消费任务状态并可能重复投递。
        return "followup" if state.get("with_followup") else "start"

    graph = StateGraph(BuildFlowState)
    graph.add_node("start", start_node)
    graph.add_node("followup", follow_node)
    graph.add_conditional_edges(
        START, route, {"start": "start", "followup": "followup"})
    graph.add_edge("start", END)
    graph.add_edge("followup", END)
    return graph.compile(checkpointer=build_checkpointer() if with_checkpointer else None)


async def run_v2_build_graph(*, payload: dict, with_followup: bool,
                             start_fn: Callable, follow_fn: Callable,
                             thread_id: str = "v2-build") -> dict:
    graph = build_v2_build_graph(start_fn, follow_fn)
    return await graph.ainvoke(
        {"payload": payload, "with_followup": bool(with_followup)},
        config={"configurable": {"thread_id": thread_id}},
    )
