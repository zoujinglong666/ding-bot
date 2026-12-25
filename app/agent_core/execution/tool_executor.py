# -*- coding: utf-8 -*-
"""执行层：工具调用的超时与异常归一化。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from collections.abc import Awaitable, Callable


@dataclass(frozen=True)
class ToolExecution:
    output: str
    ok: bool
    error: str = ""


async def execute_tool(
    runner: Callable[[], Awaitable[str]],
    timeout: int,
) -> ToolExecution:
    try:
        output = await asyncio.wait_for(runner(), timeout=timeout)
        return ToolExecution(str(output or ""), True)
    except TimeoutError:
        return ToolExecution(
            f"工具执行超时（超过 {float(timeout):.2f} 秒未返回，已取消），请如实告知用户本次查询失败",
            False, "timeout")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        return ToolExecution(
            f"工具执行异常：{type(e).__name__}: {e}", False,
            f"{type(e).__name__}: {e}")
