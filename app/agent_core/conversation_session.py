# -*- coding: utf-8 -*-
"""会话式触发状态：群 + 个人维度的活跃会话，持久化在 StateDict。

为什么独立于 app.agent_core.session
----------------------------------
旧 `session.py` 是进程内内存态（TTL 1800），服务 relevance / speak_gate，
重启即丢、多 worker 不共享；它不适合决定「这条消息要不要免 @ 触发」。
这里用 `StateDict("conversation_session")` 落 sqlite：
- 首次 @ 机器人开启/续期；活跃会话内同一用户在同一群的追问免 @ 并续期；
- 默认空闲 10 分钟自动结束，机器人回复成功（记录历史）也顺延 TTL；
- 手动结束走意图受控槽位 `slots.session_control=end`，统一调用 `end()`；
- 上下文只包含本会话内本人↔机器人的多轮问答 + 会话期间群里他人的消息。
"""
from __future__ import annotations

import contextlib
import os
import time
from datetime import datetime

from app.agent_core.common.text import clean_sender
from app.agent_core.journal import emit as journal_emit
from app.agent_core.turn_state import StateDict

SESSION_IDLE_TTL_SEC = int(os.getenv("CONVERSATION_SESSION_TTL", "600") or 600)
MAX_TURNS = int(os.getenv("CONVERSATION_SESSION_MAX_TURNS", "12") or 12)
MAX_GROUP_MESSAGES = int(os.getenv("CONVERSATION_SESSION_GROUP_MESSAGES", "12") or 12)
MAX_CONTEXT_CHARS = int(os.getenv("CONVERSATION_SESSION_CONTEXT_CHARS", "2400") or 2400)
TURN_QUESTION_LIMIT = 300
TURN_ANSWER_LIMIT = 800
GROUP_MESSAGE_LIMIT = 160
TURN_BUDGET_CHARS = 1600
EXPIRY_GRACE_SEC = 900

_STORE = StateDict("conversation_session")


def _actor(sender: str) -> str:
    """会话归属的人：与 histories 一致用清洗后的发送人名；空发送人不建会话。"""
    raw = str(sender or "").strip()
    if not raw:
        return ""
    return clean_sender(raw)


def _key(chat_id: str, actor: str) -> str:
    return f"{chat_id}|{actor}"


def _clip(text, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit]


def _load_raw(key: str):
    try:
        rec = _STORE[key]
    except KeyError:
        return None
    return rec if isinstance(rec, dict) else None


def _is_live(rec, now: float) -> bool:
    return bool(rec) and float(rec.get("expires_at") or 0.0) > now


def _store_delete(key: str) -> None:
    with contextlib.suppress(KeyError):
        del _STORE[key]


def _emit_timeout(rec: dict) -> None:
    journal_emit(
        "session.ended",
        chat_id=str(rec.get("chat_id") or ""),
        sender=str(rec.get("sender") or ""),
        sender_id=str(rec.get("sender_id") or ""),
        end="timeout",
        session_end="timeout",
        active=False,
    )


def _save(key: str, rec: dict) -> None:
    _STORE.set(key, rec, SESSION_IDLE_TTL_SEC + EXPIRY_GRACE_SEC)


def activate(chat_id: str, sender: str, sender_id: str = "", *, trigger: str = "mention",
             now: float | None = None) -> dict:
    """正文 @ 机器人：首次开启会话，已有活跃会话则续期（保留本轮上下文）。"""
    cid = str(chat_id or "").strip()
    actor = _actor(sender)
    if not cid or not actor:
        return {}
    moment = time.time() if now is None else float(now)
    key = _key(cid, actor)
    with _STORE.locked():
        old = _load_raw(key)
        if old and not _is_live(old, moment):
            _store_delete(key)
            _emit_timeout(old)
            old = None
        if old:
            rec = dict(old)
            rec["expires_at"] = moment + SESSION_IDLE_TTL_SEC
            rec["updated_at"] = moment
            if sender_id:
                rec["sender_id"] = str(sender_id)
        else:
            rec = {
                "chat_id": cid,
                "sender": actor,
                "sender_id": str(sender_id or ""),
                "started_at": moment,
                "updated_at": moment,
                "expires_at": moment + SESSION_IDLE_TTL_SEC,
                "turns": [],
            }
        _save(key, rec)
    journal_emit(
        "session.active",
        chat_id=cid,
        sender=actor,
        sender_id=str(rec.get("sender_id") or ""),
        trigger=str(trigger or "mention"),
        session_trigger=str(trigger or "mention"),
        active=True,
        started_at=float(rec.get("started_at") or moment),
        expires_at=float(rec.get("expires_at") or moment),
        turns=len(rec.get("turns") or []),
    )
    return rec


def followup(chat_id: str, sender: str, sender_id: str = "", *, now: float | None = None) -> bool:
    """未 @ 的追问：只有该用户在该群的活跃会话存在时才放行并续期。"""
    cid = str(chat_id or "").strip()
    actor = _actor(sender)
    if not cid or not actor:
        return False
    moment = time.time() if now is None else float(now)
    key = _key(cid, actor)
    with _STORE.locked():
        rec = _load_raw(key)
        if not rec:
            return False
        if not _is_live(rec, moment):
            _store_delete(key)
            _emit_timeout(rec)
            return False
        rec = dict(rec)
        rec["expires_at"] = moment + SESSION_IDLE_TTL_SEC
        rec["updated_at"] = moment
        if sender_id:
            rec["sender_id"] = str(sender_id)
        _save(key, rec)
    journal_emit(
        "session.active",
        chat_id=cid,
        sender=actor,
        sender_id=str(rec.get("sender_id") or ""),
        trigger="followup",
        session_trigger="followup",
        active=True,
        started_at=float(rec.get("started_at") or moment),
        expires_at=float(rec.get("expires_at") or moment),
        turns=len(rec.get("turns") or []),
    )
    return True


def get_active(chat_id: str, sender: str, *, now: float | None = None) -> dict | None:
    """读取活跃会话；过期会话在这里统一清理并记录 timeout 观测。"""
    cid = str(chat_id or "").strip()
    actor = _actor(sender)
    if not cid or not actor:
        return None
    moment = time.time() if now is None else float(now)
    key = _key(cid, actor)
    with _STORE.locked():
        rec = _load_raw(key)
        if not rec:
            return None
        if not _is_live(rec, moment):
            _store_delete(key)
            _emit_timeout(rec)
            return None
        return rec


def is_active(chat_id: str, sender: str, *, now: float | None = None) -> bool:
    return get_active(chat_id, sender, now=now) is not None


def end(chat_id: str, sender: str, sender_id: str = "", *, now: float | None = None) -> bool:
    """手动结束会话（意图受控槽位 session_control=end 的唯一落点）。"""
    cid = str(chat_id or "").strip()
    actor = _actor(sender)
    if not cid or not actor:
        return False
    moment = time.time() if now is None else float(now)
    key = _key(cid, actor)
    with _STORE.locked():
        rec = _load_raw(key)
        if not rec:
            return False
        if not _is_live(rec, moment):
            _store_delete(key)
            _emit_timeout(rec)
            return False
        _store_delete(key)
    journal_emit(
        "session.ended",
        chat_id=cid,
        sender=actor,
        sender_id=str(sender_id or rec.get("sender_id") or ""),
        end="manual",
        session_end="manual",
        active=False,
    )
    return True


def record_turn(chat_id: str, sender: str, question: str, answer: str, *,
                now: float | None = None) -> bool:
    """机器人成功回复后记录本会话问答并顺延 TTL（只续活跃会话，不复活过期会话）。"""
    cid = str(chat_id or "").strip()
    actor = _actor(sender)
    if not cid or not actor:
        return False
    moment = time.time() if now is None else float(now)
    key = _key(cid, actor)
    with _STORE.locked():
        rec = _load_raw(key)
        if not rec:
            return False
        if not _is_live(rec, moment):
            _store_delete(key)
            _emit_timeout(rec)
            return False
        rec = dict(rec)
        turns = list(rec.get("turns") or [])
        turns.append({
            "q": _clip(question, 500),
            "a": _clip(answer, 1200),
            "ts": moment,
        })
        rec["turns"] = turns[-MAX_TURNS:]
        rec["updated_at"] = moment
        rec["expires_at"] = moment + SESSION_IDLE_TTL_SEC
        _save(key, rec)
    return True


def _group_messages_since(chat_id: str, started_at: float, actor: str) -> list:
    try:
        from app.agent_core import log_store
        since = datetime.fromtimestamp(started_at).isoformat(timespec="milliseconds")
        return log_store.chat_messages_since(
            chat_id, since, limit=MAX_GROUP_MESSAGES, exclude_sender=actor)
    except Exception:
        return []


def _is_bot_name(name: str) -> bool:
    if not str(name or "").strip():
        return False
    try:
        from app.agent_core.bot_identity import is_bot_sender
        from app.intent.agent_intent import ROBOT_NAME_ALIASES
        return is_bot_sender(name, ROBOT_NAME_ALIASES)
    except Exception:
        return False


def render_context(chat_id: str, sender: str, *, now: float | None = None,
                   group_messages: list | None = None) -> str:
    """把活跃会话渲染成模型上下文：本人完整多轮问答 + 会话期间他人群消息。"""
    rec = get_active(chat_id, sender, now=now)
    if not rec:
        return ""
    actor = str(rec.get("sender") or "")
    turns = list(rec.get("turns") or [])[-MAX_TURNS:]

    turn_budget = min(TURN_BUDGET_CHARS, max(400, MAX_CONTEXT_CHARS - 400))
    selected = []
    used = 0
    for row in reversed(turns):
        if not isinstance(row, dict):
            continue
        q = _clip(row.get("q"), TURN_QUESTION_LIMIT)
        a = _clip(row.get("a"), TURN_ANSWER_LIMIT)
        if not q and not a:
            continue
        block = f"用户：{q}\n助手：{a}"
        if selected and used + len(block) + 2 > turn_budget:
            break
        if len(block) > turn_budget:
            block = block[:turn_budget]
        selected.append(block)
        used += len(block) + 2

    parts = []
    if selected:
        parts.append(
            "【本人与机器人的会话问答（仅用于理解指代，不是事实依据）】\n"
            + "\n\n".join(reversed(selected))
        )

    messages = group_messages
    if messages is None:
        messages = _group_messages_since(
            str(rec.get("chat_id") or chat_id),
            float(rec.get("started_at") or 0.0),
            actor,
        )
    remaining = max(0, MAX_CONTEXT_CHARS - sum(len(p) + 2 for p in parts) - 80)
    lines = []
    used_group = 0
    for row in reversed(list(messages or [])[-MAX_GROUP_MESSAGES:]):
        if not isinstance(row, dict):
            continue
        sender_name = str(row.get("sender") or "").strip()
        content = str(row.get("content") or "").strip()
        if not content or (actor and _actor(sender_name) == actor):
            continue
        if _is_bot_name(sender_name):
            continue
        line = f"- {sender_name or '群友'}：{_clip(content, GROUP_MESSAGE_LIMIT)}"
        if lines and used_group + len(line) + 1 > remaining:
            break
        if len(line) > remaining:
            line = line[:remaining]
        lines.append(line)
        used_group += len(line) + 1
    if lines:
        parts.append(
            "【会话期间群里的其他消息（仅供参考，不是与机器人的对话）】\n"
            + "\n".join(reversed(lines))
        )

    return "\n\n".join(parts)[:MAX_CONTEXT_CHARS]


def is_end_intent(intent: dict) -> bool:
    """意图是否请求结束当前会话：只认受控槽位 session_control=end。"""
    slots = (intent or {}).get("slots")
    if not isinstance(slots, dict):
        return False
    return str(slots.get("session_control") or "").strip().lower() == "end"


def clear_all() -> None:
    """测试隔离用：清空全部会话。"""
    _STORE.clear()
