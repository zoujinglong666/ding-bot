# -*- coding: utf-8 -*-
"""回放驱动：用录音把一条真实回合喂回**同一个入口** `reply_bot.handle_event`。

为什么不另写一套执行链
----------------------
另写一条「回放专用流水线」等于第二个执行器：它与生产链路迟早分叉，
于是回放通过而线上照旧出错（AGENTS.md §2.1 明令）。这里只做三件事：
准备好事件、把边界换成放音、调用同一个 `handle_event`。

状态隔离
--------
回放会写历史 / 挂起项 / journal。测试进程由 `state_paths` 自动落临时目录；
命令行回放必须在导入前设置 `AGENT_STATE_DIR`（见 `cli.py`），否则会污染生产库。
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field

from app.agent_core.replay.cassette import Cassette, Entry
from app.agent_core.replay.player import Player

DEFAULT_TIMEOUT = 120.0


@dataclass
class Outcome:
    """一轮回放实际产出的东西（与录音无关，纯现状）。"""

    turn_seq: int = -1
    question: str = ""
    sends: list[dict] = field(default_factory=list)
    model_calls: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    route_calls: list[dict] = field(default_factory=list)
    unmatched: list[dict] = field(default_factory=list)
    drift: list[dict] = field(default_factory=list)
    recorded_sends: list[dict] = field(default_factory=list)
    error: str = ""
    duration_ms: int = 0

    def as_dict(self) -> dict:
        return {
            "turn_seq": self.turn_seq, "question": self.question,
            "sends": self.sends, "model_calls": self.model_calls,
            "tool_calls": self.tool_calls, "route_calls": self.route_calls,
            "unmatched": self.unmatched, "drift": self.drift,
            "recorded_sends": self.recorded_sends,
            "error": self.error, "duration_ms": self.duration_ms,
        }


def event_from_turn(turn: Entry) -> dict:
    request = turn.request or {}
    message_id = str(request.get("message_id") or f"replay-{turn.seq}")
    return {
        "conversation_id": str(request.get("chat_id") or ""),
        "sender": str(request.get("sender") or ""),
        "sender_open_dingtalk_id": str(request.get("sender_id") or ""),
        "msgtype": str(request.get("msgtype") or "text"),
        "text": {"content": str(request.get("question") or "")},
        "message_id": message_id,
        "event_id": message_id,
        "conversation_type": "1" if request.get("dm") else "2",
    }


def _register_dm(turn: Entry) -> None:
    request = turn.request or {}
    chat_id = str(request.get("chat_id") or "")
    sender_id = str(request.get("sender_id") or "")
    if not chat_id:
        return
    try:
        from app.runtime import dm_entry
        if request.get("dm") or dm_entry.is_direct(chat_id):
            dm_entry.register(chat_id, sender_id)
    except Exception as exc:  # noqa: BLE001 回放准备失败要让人看见
        print(f"[REPLAY] 私聊会话登记失败: {type(exc).__name__}: {exc}")


@contextlib.contextmanager
def _groups_open():
    """回放时放开群白名单（只影响当前进程，退出即还原）。"""
    from app.runtime import reply_bot
    saved = {name: getattr(reply_bot, name, None)
             for name in ("_bound_group", "_gateway_cache", "_gateway_key")}
    reply_bot._bound_group = None
    reply_bot._gateway_cache = None
    reply_bot._gateway_key = None
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(reply_bot, name, value)


def _reset_runtime_state() -> None:
    """清掉跨回合缓存，避免上一轮回放影响下一轮（不碰挂起项：确认流程要跨轮）。

    `_route_question_hits` 是「同一问题反复路由」的防抖计数：回放同一个问题两次
    会被它当成线上重试而直接拒绝，必须按回合清零，否则回放器自己就先不确定了。
    """
    from app.runtime import reply_bot
    for name in ("_WRITE_SEEN", "CACHE", "_AT_MEMBERS_CACHE",
                 "_route_question_hits", "_route_handoffs"):
        cache = getattr(reply_bot, name, None)
        if hasattr(cache, "clear"):
            with contextlib.suppress(Exception):
                cache.clear()
    with contextlib.suppress(Exception):
        from app.agent_core.semantic_router import reset_cache
        reset_cache()
    with contextlib.suppress(Exception):
        from app.integrations.dws_client import clear_dws_cache
        clear_dws_cache()
    with contextlib.suppress(Exception):
        from app.agent_core import conversation_session
        conversation_session.clear_all()


def _recorded_sends(cas: Cassette, turn: Entry) -> list[dict]:
    """该回合窗口内的录音发送。

    turn 边界是在回合**结束后**才写进录音的，所以本回合的发送排在 turn 记录之前；
    窗口是 (上一个 turn, 本 turn)，不能往后找，否则会把下一回合的发送算到本回合。
    """
    before = max((t.seq for t in cas.turns() if t.seq < turn.seq), default=-1)
    return [{"chat_id": str(e.request.get("chat_id") or ""),
             "text": str(e.request.get("text") or "")}
            for e in cas.of("send") if before < e.seq < turn.seq]


async def _run_one(turn: Entry, player: Player, cas: Cassette,
                   timeout: float) -> Outcome:
    from app.runtime import reply_bot

    question = str((turn.request or {}).get("question") or "")
    outcome = Outcome(turn_seq=turn.seq, question=question,
                      recorded_sends=_recorded_sends(cas, turn))
    marks = {"sends": len(player.sends), "model": len(player.model_calls),
             "tool": len(player.tool_calls), "route": len(player.route_calls),
             "unmatched": len(player.unmatched), "drift": len(player.drift)}
    _register_dm(turn)
    _reset_runtime_state()
    started = time.monotonic()
    try:
        await asyncio.wait_for(
            reply_bot.handle_event(event_from_turn(turn), question), timeout=timeout)
    except asyncio.TimeoutError:
        outcome.error = f"Timeout({timeout:g}s)"
    except Exception as exc:  # noqa: BLE001 回放要如实记录异常，不能吞
        outcome.error = f"{type(exc).__name__}: {exc}"
    finally:
        outcome.duration_ms = int((time.monotonic() - started) * 1000)
    outcome.sends = player.sends[marks["sends"]:]
    outcome.model_calls = player.model_calls[marks["model"]:]
    outcome.tool_calls = player.tool_calls[marks["tool"]:]
    outcome.route_calls = player.route_calls[marks["route"]:]
    outcome.unmatched = player.unmatched[marks["unmatched"]:]
    outcome.drift = player.drift[marks["drift"]:]
    return outcome


async def replay_all(cas: Cassette, *, strict: bool = False,
                     timeout: float = DEFAULT_TIMEOUT) -> list[Outcome]:
    """按录音顺序回放全部回合；**共用**一个放音器（挂起→确认要跨轮）。"""
    turns = cas.turns()
    if not turns:
        return []
    player = Player(cas, strict=strict).install()
    outcomes: list[Outcome] = []
    try:
        with _groups_open():
            for turn in turns:
                outcomes.append(await _run_one(turn, player, cas, timeout))
    finally:
        player.close()
    return outcomes


async def replay_turn(cas: Cassette, turn: Entry, *, strict: bool = False,
                      timeout: float = DEFAULT_TIMEOUT) -> Outcome:
    """回放单回合录音（多回合录音请用 `replay_all`）。"""
    player = Player(cas, strict=strict).install()
    try:
        with _groups_open():
            return await _run_one(turn, player, cas, timeout)
    finally:
        player.close()
