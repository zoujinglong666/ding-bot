# -*- coding: utf-8 -*-
"""命名链：按调用点复用同一模型封装，参数与原 AsyncOpenAI 调用对齐。"""
from __future__ import annotations

from collections.abc import Callable

from app.langchain_bridge.config import chain_enabled
from app.langchain_bridge.llm import invoke_text

CHAIN_DEFAULTS: dict[str, dict] = {
    "intent": {"temperature": 0.0, "max_tokens": 500},
    "route": {"temperature": 0.0, "max_tokens": 80},
    "clarify": {"temperature": 0.3, "max_tokens": 300},
    "roleplay": {"temperature": 0.7, "max_tokens": 600},
    "tool_choice": {"temperature": 0.0, "max_tokens": 400},
    # 2026-12-25：规划器输出含多步 args/purpose 的中文 JSON，600 tokens 会被截断
    # 导致 JSON 解析失败回退 ReAct（tfb1d9da1 106s 耗尽预算）；提高到 1200。
    "planner": {"temperature": 0.1, "max_tokens": 1200},
    "answer": {"temperature": 0.2, "max_tokens": 2048},
    "rewrite": {"temperature": 0.0, "max_tokens": 1200},
    "taxonomy": {"temperature": 0.0, "max_tokens": 300},
    "vision": {"temperature": 0.0, "max_tokens": 300},
}


async def invoke_named(name: str, *, system: str = "", user: str = "",
                       messages: list[dict] | None = None,
                       timeout: float = 30.0,
                       trace_fn: Callable[[str, object], None] | None = None,
                       **overrides) -> str | None:
    """链未开启或执行失败时返回 None，调用方原样回落到旧实现。"""
    if not chain_enabled(name):
        return None
    params = dict(CHAIN_DEFAULTS.get(name, {}))
    params.update(overrides)
    callbacks = None
    if trace_fn is not None:
        from app.langchain_bridge.callbacks import TraceCallbackHandler
        callbacks = [TraceCallbackHandler(trace_fn)]
    return await invoke_text(system=system, user=user, messages=messages,
                             timeout=timeout, callbacks=callbacks, **params)
