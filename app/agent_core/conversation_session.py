# -*- coding: utf-8 -*-
"""会话式触发状态：群 + 个人维度的活跃会话，持久化在 StateDict。

为什么独立于 app.agent_core.session
----------------------------------
旧 `session.py` 是进程内内存态（TTL 1800），服务 relevance / speak_gate，
重启即丢、多 worker 不共享；它不适合决定「这条消息要不要免 @ 触发」。
这里用 `StateDict("conversation_session")` 落 sqlite：
- 首次 @ 机器人开启/续期；活跃会话内同一用户在同一群的追问免 @ 并续期；
- 默认空闲 10 分钟自动结束，机器人回复成功（记录历史）也顺延 TTL；
- 语义结束统一走受控槽位 `slots.session_control`（唯一枚举 `end` / `silent_end`）：
  `end` 明确收尾并回执；`silent_end` 是用户转去跟群友说话/不再继续问机器人，
  静默结束会话（不回复、清挂起、不再接后续群聊），统一调用 `end(reason=...)`；
- 上下文只包含本会话内本人↔机器人的多轮问答 + 会话期间群里他人的消息。
"""
from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass
from datetime import datetime

from app.agent_core.common.text import clean_sender
from app.agent_core.journal import emit as journal_emit
from app.agent_core.turn_state import StateDict

SESSION_IDLE_TTL_SEC = int(os.getenv("CONVERSATION_SESSION_TTL", "600") or 600)
# 智能结束（模型 session_control=end/silent_end）：=0 时只保留固定命令/超时，行为可回退。
SMART_END_ENABLED = os.getenv("SESSION_SMART_END_ENABLED", "1") != "0"
END_ACTION = "end"
SILENT_END_ACTION = "silent_end"
IGNORE_ACTION = "ignore"
REJECT_ACTION = "reject"
NONE_ACTION = "none"
CONTROL_END = "end"
CONTROL_SILENT_END = "silent_end"
_CONTROL_VALUES = frozenset({CONTROL_END, CONTROL_SILENT_END})


@dataclass(frozen=True)
class EndDecision:
    """智能结束裁决：模型给语义信号，本模块统一判断能否真正结束会话。"""

    action: str
    reason: str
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


def _emit_timeout(rec: dict, now: float | None = None) -> None:
    moment = time.time() if now is None else float(now)
    started = float(rec.get("started_at") or moment)
    journal_emit(
        "session.ended",
        chat_id=str(rec.get("chat_id") or ""),
        sender=str(rec.get("sender") or ""),
        sender_id=str(rec.get("sender_id") or ""),
        end="timeout",
        session_end="timeout",
        active=False,
        turns=len(rec.get("turns") or []),
        duration_ms=max(0, int((moment - started) * 1000)),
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


def probe_followup(chat_id: str, sender: str, *, now: float | None = None) -> bool:
    """网关免 @ 预检：只确认该用户在本群是否有活跃会话，不续期、不记 followup。

    真正续期/记 session.active 必须等意图阶段裁决（模型给出 `session_control`
    后由 `evaluate_end` 统一判定继续追问 / 收尾回执 / 静默结束）。
    """
    return is_active(chat_id, sender, now=now)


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


def end(chat_id: str, sender: str, sender_id: str = "", *, now: float | None = None,
        reason: str = "manual") -> bool:
    """结束会话的唯一状态落点（固定命令 / 模型语义 / 超时统一走这里）。

    reason 取值：manual（固定命令）、semantic（模型 session_control=end）、
    silent（模型 session_control=silent_end 静默结束）、timeout。
    """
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
            _emit_timeout(rec, moment)
            return False
        _store_delete(key)
    started = float(rec.get("started_at") or moment)
    end_reason = str(reason or "manual")
    journal_emit(
        "session.ended",
        chat_id=cid,
        sender=actor,
        sender_id=str(sender_id or rec.get("sender_id") or ""),
        end=end_reason,
        session_end=end_reason,
        active=False,
        turns=len(rec.get("turns") or []),
        duration_ms=max(0, int((moment - started) * 1000)),
    )
    return True


def prompt_state(chat_id: str, sender: str, *, now: float | None = None) -> str:
    """给意图模型的有界会话状态（结构化事实，帮助判断是否在收尾）。"""
    rec = get_active(chat_id, sender, now=now)
    if not rec:
        return "无活跃会话"
    moment = time.time() if now is None else float(now)
    turns = len(rec.get("turns") or [])
    remaining = max(0.0, float(rec.get("expires_at") or 0.0) - moment)
    minutes = max(1, int((remaining + 59) // 60))
    return f"活跃（已进行 {turns} 轮，空闲约 {minutes} 分钟后自动结束）"


def evaluate_end(chat_id: str, sender: str, sender_id: str, intent: dict | None,
                 *, now: float | None = None, enabled: bool | None = None) -> EndDecision:
    """模型收尾信号 → 结束资格裁决（唯一归属）。

    模型只负责判断「用户是不是要收尾 / 是不是转去跟别人说话」；这里做结构性门禁：
      - 无活跃会话 / 活跃但尚无问答 → 忽略槽位（正常回答，不能回「没有会话」）；
      - 还有多任务/工具计划/澄清需求 → 拒绝并剥槽位（用户还有事，不能结束）；
      - 活跃且已有问答、且没有其它任务时：
          * session_control=end → 明确收尾，发结束回执；
          * session_control=silent_end → 静默结束（用户在和群友说话/不再问我），不发回执。
    """
    control = requested_control(intent)
    if not control:
        return EndDecision(NONE_ACTION, "not_requested")
    smart = SMART_END_ENABLED if enabled is None else bool(enabled)
    if not smart:
        return EndDecision(IGNORE_ACTION, "smart_end_disabled")
    rec = get_active(chat_id, sender, now=now)
    if rec is None:
        return EndDecision(IGNORE_ACTION, "inactive")
    if not list(rec.get("turns") or []):
        return EndDecision(IGNORE_ACTION, "no_turns")
    data = intent if isinstance(intent, dict) else {}
    intent_name = str(data.get("intent") or "").strip()
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    if intent_name == "multi_task":
        return EndDecision(REJECT_ACTION, "multi_task")
    subtasks = slots.get("subtasks")
    if isinstance(subtasks, list) and subtasks:
        return EndDecision(REJECT_ACTION, "has_subtasks")
    if bool(data.get("need_clarify")):
        return EndDecision(REJECT_ACTION, "need_clarify")
    next_action = str(data.get("next_action") or "").strip().lower()
    if next_action and next_action != "commit":
        return EndDecision(REJECT_ACTION, f"next_action:{next_action}")
    plan = data.get("plan")
    if isinstance(plan, list) and plan:
        return EndDecision(REJECT_ACTION, "has_plan")
    if bool(data.get("need_tools")):
        return EndDecision(REJECT_ACTION, "has_plan")
    if control == CONTROL_SILENT_END:
        return EndDecision(SILENT_END_ACTION, "not_addressed")
    return EndDecision(END_ACTION, "semantic")


def strip_end_slot(intent: dict | None) -> bool:
    """被拒绝/忽略的收尾槽位必须剥掉，避免进入下游处理器被当成别的动作。"""
    slots = (intent or {}).get("slots") if isinstance(intent, dict) else None
    if isinstance(slots, dict) and "session_control" in slots:
        slots.pop("session_control", None)
        return True
    return False


def looks_like_session_closing(text: str) -> bool:
    """挂起澄清场景的预门禁：是否像在收尾/放弃（语义示例判定，不是关键词表）。

    只用于决定「这条消息该不该并回旧澄清」；真正是否结束仍由意图模型
    slots.session_control + evaluate_end 裁决。
    """
    from app.agent_core.semantic_labels import classify
    return classify(str(text or ""), "session_closing",
                    min_score=0.60, default="no").label == "yes"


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


def normalize_session_control(value) -> str:
    """会话控制受控枚举唯一归一：end（收尾回执）/ silent_end（静默结束）/ 空。"""
    text = str(value or "").strip().lower()
    return text if text in _CONTROL_VALUES else ""


def requested_control(intent: dict) -> str:
    """读取意图里的会话控制语义信号（受控枚举，脏值视为未请求）。"""
    slots = (intent or {}).get("slots")
    if not isinstance(slots, dict):
        return ""
    return normalize_session_control(slots.get("session_control"))


def is_end_intent(intent: dict) -> bool:
    """意图是否请求结束当前会话：受控槽位 session_control=end|silent_end。"""
    return bool(requested_control(intent))


def clear_all() -> None:
    """测试隔离用：清空全部会话。"""
    _STORE.clear()
