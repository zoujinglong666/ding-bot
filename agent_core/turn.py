# -*- coding: utf-8 -*-
"""一轮答复的不可变上下文：异常说明 → 发送 → 成功后写历史，只在此处编排。

对应 AGENTS.md I1/I3：一轮只允许一个出口；模型失败必须如实说明。
真实发送/记录/脱敏函数由调用方注入，本模块不依赖 reply_bot，便于单测。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass(frozen=True)
class Turn:
    chat_id: str
    sender: str
    sender_id: str
    question: str
    answer: str
    tag: str = ""


SendFn = Callable[[str, str], Awaitable[bool]]
RecordFn = Callable[..., None]
NoticeFn = Callable[[str], str]
SafeLogFn = Callable[[str, str], str]
NameFn = Callable[[str, str], str]


async def compose_turn(
    turn: Turn, *, send: SendFn, record: RecordFn | None, notice: NoticeFn,
    safe_log: SafeLogFn, display_name: NameFn,
    polish: Callable[[str], str] | None = None,
) -> bool:
    """发送前的唯一文本处理点：polish 由调用方注入证据裁决等规则。

    证据块不在出站层用正则截断，而是在进入 compose 时由 tool_evidence
    的唯一归属点处理；本模块只负责按时序编排，不内置任何关键词判断。
    """
    text = turn.answer
    if polish is not None:
        text = polish(text)
    text = notice(text)
    sent = bool(await send(turn.chat_id, text))
    if sent and record is not None:
        safe_q = safe_log(turn.chat_id, turn.question)
        safe_a = safe_log(turn.chat_id, text)
        record(turn.chat_id,
               f"{display_name(turn.sender, turn.sender_id)} 问：{safe_q}",
               safe_a, turn.sender)
    return sent
