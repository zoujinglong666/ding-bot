# -*- coding: utf-8 -*-
"""不确定性边界的唯一登记表。

回放能成立的前提是「哪些东西算外部输入」只有一份定义：模型网关、工具执行、
真正发送、向量路由、回合入口，共五类。录音与放音都只读这张表，
新增一类边界必须在这里登记一次，而不是在 recorder/player 各写一份。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass

from app.agent_core.replay.cassette import KINDS


@dataclass(frozen=True)
class Seam:
    kind: str                          # 见 cassette.KINDS
    module: str                        # 模块名（惰性导入，避免循环依赖）
    path: tuple[str, ...]              # 模块内的属性路径，如 ("_Completions","create")
    is_async: bool = True
    player_skips: bool = False         # 只录不放（回合入口由 runner 直接调用）

    def owner(self):
        """属性所在的容器（模块或类）；用于 setattr 替换/恢复。"""
        owner = importlib.import_module(self.module)
        for name in self.path[:-1]:
            owner = getattr(owner, name)
        return owner

    @property
    def attr(self) -> str:
        return self.path[-1]

    def resolve(self):
        return getattr(self.owner(), self.attr)

    def describe(self) -> str:
        return f"{self.module}.{'.'.join(self.path)}"


SEAMS: tuple[Seam, ...] = (
    # 回合入口：录音时记下「事件 + 问题」，回放由 runner 直接调 handle_event。
    Seam("turn", "app.runtime.reply_bot", ("handle_event",), is_async=True, player_skips=True),
    # 模型网关：所有调用点都走 ai_client.chat.completions.create，边界只有一个。
    Seam("model", "app.integrations.model_gateway", ("_Completions", "create")),
    # 工具唯一执行器。
    Seam("tool", "app.runtime.reply_bot", ("_run_tool_impl",)),
    # 文本出口：主链引用与底层实现各一处，避免漏录。
    Seam("send", "app.runtime.reply_bot", ("send_reply",)),
    Seam("send", "app.runtime.message_delivery", ("send_reply",)),
    # 向量路由依赖 embedding，换机器结果会变，必须录。
    Seam("route", "app.runtime.reply_bot", ("semantic_route",), is_async=False),
)


def seams_of(kind: str) -> list[Seam]:
    return [s for s in SEAMS if s.kind == kind]


def validate_registry() -> None:
    """登记表自检：kind 必须都在 KINDS 里，否则说明有人绕过统一口径。"""
    unknown = sorted({s.kind for s in SEAMS} - set(KINDS))
    if unknown:
        raise ValueError(f"未登记的边界类型: {unknown}")
