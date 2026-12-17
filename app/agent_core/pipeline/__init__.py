# -*- coding: utf-8 -*-
"""六阶段裁决层：准入 / 意图 / 计划 / 覆盖 / 发送 / 降级。

每个阶段只返回 `Decision`，不自己发消息；发送只发生在 `reply_bot`
的编排点（内部经 `app.agent_core.turn.compose_turn` 单出口）。

注意：这里**不要**把 `decision.degrade()` 再导出成 `degrade`——那会和
`app.agent_core.pipeline.degrade` 这个子模块同名，`from app.agent_core.pipeline import degrade`
取到的是函数而不是模块，排查起来非常费劲。构造降级决策请直接
`from app.agent_core.pipeline.decision import degrade`。
"""
from app.agent_core.pipeline.decision import (
    CONTINUE,
    DEGRADE,
    REPLY,
    STOP,
    Decision,
    proceed,
    reply,
    stop,
)

__all__ = [
    "CONTINUE", "DEGRADE", "REPLY", "STOP", "Decision",
    "proceed", "reply", "stop",
]
