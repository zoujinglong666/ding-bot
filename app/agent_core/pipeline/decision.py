# -*- coding: utf-8 -*-
"""阶段裁决的唯一契约。

设计约束（AGENTS.md I1/I3）：
- 阶段只做裁决，返回 `Decision`，不直接发消息；
- 真正发送只发生在编排点，且文本出口仍是 `app.agent_core.turn.compose_turn`；
- 降级必须走 `degrade`，让编排点知道「这是降级结果，需要告知用户」。
"""
from __future__ import annotations

from dataclasses import dataclass, field

CONTINUE = "continue"   # 交给下一阶段
REPLY = "reply"         # 本轮答案已确定，由编排点发送
STOP = "stop"           # 本轮无需再发（固定命令已发 / 有意静默）
DEGRADE = "degrade"     # 模型链路失败，发送时必须带异常说明


@dataclass(frozen=True)
class Decision:
    """一个阶段的裁决结果。

    `reason` 只用于日志与观测，不参与对外话术；`payload` 给后续阶段传结构化事实。
    """

    action: str
    answer: str = ""
    tag: str = ""
    reason: str = ""
    payload: dict = field(default_factory=dict)

    @property
    def done(self) -> bool:
        return self.action != CONTINUE


def proceed() -> Decision:
    """交给下一阶段。"""
    return Decision(CONTINUE)


def stop(reason: str = "") -> Decision:
    """本轮已有旁路发送（或有意静默），编排点不再发文本。"""
    return Decision(STOP, reason=reason)


def reply(answer: str, tag: str = "REPLY", reason: str = "") -> Decision:
    """答案已确定，交给编排点走单出口发送。"""
    return Decision(REPLY, answer=str(answer or ""), tag=tag, reason=reason)


def degrade(answer: str, reason: str, tag: str = "DEGRADE") -> Decision:
    """降级结果：编排点发送时必须带上异常说明（I3）。"""
    return Decision(DEGRADE, answer=str(answer or ""), tag=tag, reason=reason)
