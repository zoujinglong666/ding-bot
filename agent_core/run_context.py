# -*- coding: utf-8 -*-
"""Run / Session / Task 的最小运行模型：支持预算、取消与恢复。"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import StrEnum

from .journal import new_id


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Budget:
    max_steps: int = 12
    max_tool_calls: int = 8
    max_tokens: int = 0
    deadline: float = 0.0

    def time_left(self) -> float:
        return max(0.0, self.deadline - time.monotonic()) if self.deadline else 0.0


@dataclass
class RunContext:
    session_id: str
    question: str = ""
    source: str = "unknown"
    actor: str = ""
    trace_id: str = field(default_factory=lambda: new_id("t"))
    run_id: str = field(default_factory=lambda: new_id("r"))
    status: RunStatus = RunStatus.PENDING
    budget: Budget = field(default_factory=Budget)
    steps: int = 0
    tool_calls: int = 0
    tokens: int = 0
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    metadata: dict = field(default_factory=dict)

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()
        self.status = RunStatus.CANCELLED

    def step(self) -> bool:
        """开始一步；返回 False 表示预算耗尽或已取消。"""
        if self.cancelled:
            return False
        if self.budget.max_steps and self.steps >= self.budget.max_steps:
            return False
        if self.budget.deadline and self.budget.time_left() <= 0:
            return False
        self.steps += 1
        return True

    def tool_call(self) -> bool:
        if self.budget.max_tool_calls and self.tool_calls >= self.budget.max_tool_calls:
            return False
        self.tool_calls += 1
        return True


_RUNS: dict[str, RunContext] = {}


def register(run: RunContext) -> RunContext:
    _RUNS[run.run_id] = run
    return run


def get(run_id: str) -> RunContext | None:
    return _RUNS.get(run_id)
