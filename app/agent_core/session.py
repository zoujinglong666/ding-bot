# -*- coding: utf-8 -*-
"""统一会话状态：让 relevance / speak_gate / planner 三层共享同一份「我在跟谁做什么」。

背景：此前三层各自独立调 LLM、靠字符串传上下文，且主动路径从不写 histories，
导致机器人主动说的话下一轮就失忆（典型症状：机器人问「要哪个产品？」，
用户答「正好要仓储的」，机器人却当成无关闲聊）。

本模块提供：
  - 近期轮次（用户消息 + 机器人主动发言，含时间与说话人）
  - 开放问题（机器人问了、用户还没答）——多轮延续的关键
  - 进行中任务（委派检索等尚未收尾的事）
三层都从这里取上下文，避免各自拼凑、口径不一。
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

# 会话过期：超过这个时间的开放问题/进行中任务视为失效，避免旧话题污染新消息
SESSION_TTL_SEC = float(1800)
MAX_TURNS = 12
MAX_SESSIONS = 500

USER = "user"
BOT = "bot"


@dataclass
class Turn:
    """一轮发言：谁、说了什么、什么时候。"""
    role: str          # USER / BOT
    speaker: str
    text: str
    ts: float


@dataclass
class SessionState:
    """单个（群, 成员）的会话状态。"""
    chat_id: str
    actor: str
    turns: deque = field(default_factory=lambda: deque(maxlen=MAX_TURNS))
    open_question: str = ""   # 机器人问了、用户还没答
    pending_task: str = ""    # 进行中的委派任务
    updated_at: float = 0.0

    def is_fresh(self, now: float | None = None) -> bool:
        moment = float(now) if now is not None else time.time()
        return (moment - float(self.updated_at or 0)) <= SESSION_TTL_SEC

    def recent_turns(self, limit: int = 6, now: float | None = None) -> list[Turn]:
        if not self.is_fresh(now):
            return []
        return list(self.turns)[-limit:]


_SESSIONS: dict[tuple[str, str], SessionState] = {}


def _key(chat_id: str, actor: str) -> tuple[str, str]:
    return (str(chat_id or ""), str(actor or ""))


def get_session(chat_id: str, actor: str) -> SessionState:
    """取（或创建）会话；不做过期清理，读取方自行判断 is_fresh。"""
    key = _key(chat_id, actor)
    state = _SESSIONS.get(key)
    if state is None:
        state = SessionState(chat_id=key[0], actor=key[1])
        _SESSIONS[key] = state
        if len(_SESSIONS) > MAX_SESSIONS:
            # 裁掉最久未更新的，避免无限增长
            oldest = sorted(_SESSIONS.items(), key=lambda kv: kv[1].updated_at)
            for k, _ in oldest[:len(_SESSIONS) - MAX_SESSIONS]:
                _SESSIONS.pop(k, None)
    return state


def record_turn(chat_id: str, actor: str, role: str, speaker: str, text: str,
                now: float | None = None) -> SessionState:
    """记录一轮发言。用户新消息会清掉开放问题（视为已作答）。"""
    moment = float(now) if now is not None else time.time()
    state = get_session(chat_id, actor)
    body = str(text or "").strip()
    if body:
        state.turns.append(Turn(role=str(role), speaker=str(speaker or ""),
                                text=body[:400], ts=moment))
    if role == USER:
        # 用户开口了：上一轮机器人问的问题视为已被回应
        state.open_question = ""
    state.updated_at = moment
    return state


def set_open_question(chat_id: str, actor: str, question: str,
                      now: float | None = None) -> None:
    """标记机器人刚问了问题、等待用户回答。"""
    state = get_session(chat_id, actor)
    state.open_question = str(question or "").strip()[:300]
    state.updated_at = float(now) if now is not None else time.time()


def set_pending_task(chat_id: str, actor: str, task: str,
                     now: float | None = None) -> None:
    """标记进行中的委派任务（尚未收尾）。"""
    state = get_session(chat_id, actor)
    state.pending_task = str(task or "").strip()[:300]
    state.updated_at = float(now) if now is not None else time.time()


def clear_pending_task(chat_id: str, actor: str) -> None:
    get_session(chat_id, actor).pending_task = ""


def render_context(chat_id: str, actor: str, limit: int = 6,
                   now: float | None = None) -> str:
    """把会话状态渲染成给 LLM 的上下文文本（三层共用同一口径）。"""
    state = get_session(chat_id, actor)
    if not state.is_fresh(now):
        return ""
    parts: list[str] = []
    turns = state.recent_turns(limit, now)
    if turns:
        lines = []
        for t in turns:
            who = "我(机器人)" if t.role == BOT else (t.speaker or "群友")
            lines.append(f"- {who}：{t.text[:160]}")
        parts.append("最近几轮对话（含我自己主动说过的话）：\n" + "\n".join(lines))
    if state.open_question:
        parts.append(f"我刚问过、对方还没回答的问题：{state.open_question}")
    if state.pending_task:
        parts.append(f"进行中的任务（尚未收尾）：{state.pending_task}")
    return "\n\n".join(parts)


def reset(chat_id: str = "", actor: str = "") -> None:
    """清空会话（测试用；不传参则全清）。"""
    if not chat_id and not actor:
        _SESSIONS.clear()
        return
    _SESSIONS.pop(_key(chat_id, actor), None)
