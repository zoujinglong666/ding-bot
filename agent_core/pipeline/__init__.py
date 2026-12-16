# -*- coding: utf-8 -*-
"""六阶段裁决层：准入 / 意图 / 计划 / 覆盖 / 发送 / 降级。

每个阶段只返回 `Decision`，不自己发消息；发送只发生在 `reply_bot`
的编排点（内部经 `agent_core.turn.compose_turn` 单出口）。
"""
from agent_core.pipeline.decision import (
    CONTINUE,
    DEGRADE,
    REPLY,
    STOP,
    Decision,
    degrade,
    proceed,
    reply,
    stop,
)

__all__ = [
    "CONTINUE", "DEGRADE", "REPLY", "STOP", "Decision",
    "degrade", "proceed", "reply", "stop",
]
