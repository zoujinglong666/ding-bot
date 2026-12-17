# -*- coding: utf-8 -*-
"""把现有 TOOL_REGISTRY 的只读工具包装为 LangChain StructuredTool。

写工具不在这里暴露，仍由 reply_bot 的写网关执行。
"""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from pydantic import BaseModel, Field


class ToolArgs(BaseModel):
    """统一入参包：避免 LangChain 把单 dict 参数改名为 v__args。"""

    args: dict[str, Any] = Field(default_factory=dict)


def build_read_tools(tool_registry: dict[str, dict],
                     runner: Callable[..., Any],
                     exclude: set[str] | None = None) -> list:
    """runner 必须复用现有 run_tool/run_tool_structured，保证网关与缓存不绕过。"""
    from langchain_core.tools import StructuredTool

    skip = set(exclude or ()) | {
        "send_dm", "send_group_message", "trigger_build", "memory_save",
        "create_calendar_event", "create_todo", "handle_approval",
        "submit_leave", "set_reminder",
    }
    tools: list = []
    for name, spec in (tool_registry or {}).items():
        if name in skip or not isinstance(spec, dict):
            continue

        async def _run(args: dict, _name: str = name) -> str:
            return str(await runner(_name, args or {}))

        tools.append(StructuredTool.from_function(
            coroutine=_run,
            name=name,
            description=str(spec.get("desc") or name)[:500],
            args_schema=ToolArgs,
        ))
    return tools
