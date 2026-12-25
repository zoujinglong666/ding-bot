# -*- coding: utf-8 -*-
"""一轮答复的不可变上下文：异常说明 → 发送 → 成功后写历史，只在此处编排。

对应 AGENTS.md I1/I3：一轮只允许一个出口；模型失败必须如实说明。
真实发送/记录/脱敏函数由调用方注入，本模块不依赖 reply_bot，便于单测。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable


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


async def say(
    chat_id: str,
    text: str,
    *,
    send: SendFn,
    record: RecordFn | None = None,
    question: str = "",
    sender: str = "",
    sender_id: str = "",
    tag: str = "NOTICE",
    notice: NoticeFn | None = None,
    safe_log: SafeLogFn | None = None,
    display_name: NameFn | None = None,
    polish: Callable[[str], str] | None = None,
) -> bool:
    """文本发送的唯一入口：回合答复与后台通知都从这里出去。

    `record` 为空时不写历史（定时提醒 / 构建播报 / 卡片回调没有本轮历史可写）；
    不传 `notice` / `safe_log` / `display_name` 时按恒等处理，供不依赖 reply_bot
    的后台服务（pipeline_service）复用同一出口。
    """
    return await compose_turn(
        Turn(chat_id=chat_id, sender=sender, sender_id=sender_id,
             question=question, answer=text, tag=tag),
        send=send, record=record,
        notice=notice or (lambda value: value),
        safe_log=safe_log or (lambda _chat_id, value: value),
        display_name=display_name or (lambda name, _sender_id: name or ""),
        polish=polish,
    )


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
    # 回复质检唯一出口：所有文本发送前都在这里校验（事实断言/数量/内部标记/引用编号），
    # 并记录 reply.verify.started / reply.verify.completed 供执行日志面板展示。
    from app.agent_core.reply_qc import verify_and_trace
    qc = verify_and_trace(
        text, question=turn.question, sender=turn.sender,
        sender_id=turn.sender_id, tag=turn.tag,
        display_name=display_name(turn.sender, turn.sender_id))
    text = qc.answer
    sent = bool(await send(turn.chat_id, text))
    if sent and record is not None:
        safe_q = safe_log(turn.chat_id, turn.question)
        safe_a = safe_log(turn.chat_id, text)
        record(turn.chat_id,
               f"{display_name(turn.sender, turn.sender_id)} 问：{safe_q}",
               safe_a, turn.sender)
    return sent
