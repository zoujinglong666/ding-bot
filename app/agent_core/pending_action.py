# -*- coding: utf-8 -*-
"""待确认写操作：挂起 → 下一轮「确认」→ 执行，唯一状态入口。

为什么需要它
------------
模型可以随口说「确认要向陈潘发送吗？」，但系统此前没有任何「待执行动作」可续：
用户回「确认」时，那句话只是历史对话里的一行文本，落地不到任何动作
（2026-12-15 私聊事故：机器人问了，用户确认了，系统却去贴了 Jenkins 日志）。

现在写操作的模型侧路径只有一条：
  模型调用写工具 → `reply_bot._run_tool_impl` 发现 `requires_confirmation` 且本轮未确认
  → `park()` 落库并回一句确认问句 → 用户回「确认」
  → `reply_bot.maybe_handle_pending_action` 取回记录，用 `confirmed=True` 重放同一个工具调用。

为什么落 StateDict 而不是内存 dict
--------------------------------
内存 dict 重启即丢（用户回「确认」时机器人会说自己没问过），多 worker 也不共享
（同一用户在另一个 worker 上的「确认」查不到挂起项）。与澄清挂起、请假草稿同源。

为什么应答词表只在这里
--------------------
「确认/取消」是**整句锚定**的应答，不是语义理解：只有本模块的 `ack_kind` 解释它，
入口层（群聊网关 / 私聊控制台）与主链都只问这一个函数，不再各自判「是不是确认」。
"""
from __future__ import annotations

import os
import re
import time

from app.agent_core.turn_state import StateDict

# 挂起有效期：超过就当作没问过（宁可不执行，也不要隔半小时突然发出去）。
DEFAULT_TTL = int(os.getenv("PENDING_ACTION_TTL", "600"))

# 纯确认应答（整句锚定）。有挂起项时接受宽松说法（「好的」「可以」就是同意）；
# 没有挂起项时只认严格说法，避免把闲聊里的「好的」当成「确认执行」。
CONFIRM_STRICT = (
    "确认", "确认发送", "确认执行", "确认一下", "确认无误", "确定",
    "执行", "发送", "发", "发吧", "发送吧", "就这么发", "发出去", "触发",
)
CONFIRM_LOOSE = CONFIRM_STRICT + ("好的", "好", "好嘞", "行", "可以", "ok", "okay", "是的", "对的")
CANCEL = (
    "取消", "取消吧", "不发了", "不发", "别发", "不要发", "算了", "撤销",
    "不用了", "不执行", "先不发", "撤销掉",
)

# 确认问句的固定构件：文案与「有没有挂起动作」的审计必须共用同一份，
# 否则 audit 会退化成另写一套关键词表（与 CONFIRM_STRICT 同一个归属点）。
CONFIRM_PREFIX = "确认要"
CONFIRM_REPLY_HINT = "回复「确认」执行"
_CONFIRM_QUESTION_BLOCK_RE = re.compile(
    re.escape(CONFIRM_PREFIX) + r".*?仅发起人本人确认生效）。", re.S)
# 应答落空时的唯一文案：审计靠它识别「用户确认了，却没有动作可执行」——
# 这正是「模型自问确认句但没挂起」在用户侧留下的最终症状。
NO_PENDING_ANSWER = "现在没有待确认的操作"

_PUNCT_RE = re.compile(r"[\s。！？!?~～.,，、；;：:]+")

_STORE = StateDict("pending_write")


def _norm(text: str) -> str:
    return _PUNCT_RE.sub("", str(text or "")).strip().lower()


def ack_kind(text: str, pending: bool = False) -> str:
    """纯应答句 → "confirm" / "cancel" / ""（不是应答句）。

    `pending` 为真表示「本轮确实有一个挂起项」，此时才接受「好的/可以」这类宽松同意，
    取消也只在这种情况下生效（否则「取消」可能是别的意思，交给正常管线）。
    """
    t = _norm(text)
    if not t:
        return ""
    if t in CONFIRM_STRICT:
        return "confirm"
    if pending and t in CONFIRM_LOOSE:
        return "confirm"
    if pending and t in CANCEL:
        return "cancel"
    return ""


def _clip(text: str, limit: int = 200) -> str:
    s = str(text or "").strip().replace("\n", " ")
    return s if len(s) <= limit else s[:limit] + "…"


def _is_direct(rec: dict) -> bool:
    """这条挂起动作发生在管理员私聊控制台里吗？群里不复述私聊的收件人与正文。"""
    try:
        from app.runtime import dm_entry
        return dm_entry.is_direct(str((rec or {}).get("chat_id") or ""))
    except Exception:
        return False


_DM_RECIPIENT_SPLIT_RE = re.compile(r"[,，、;；\n]+")


def dm_recipients(args: dict) -> list[str]:
    """send_dm 收件人唯一归一：单人 name 与批量 names 合并去重（保序）。

    执行器校验、处理器发送、待确认文案都读这一份，避免「name 支持批量、
    names 却只发第一个」这类口径分叉。
    """
    a = args if isinstance(args, dict) else {}
    items: list[str] = []
    name = str(a.get("name") or "").strip()
    if name:
        items.append(name)
    names = a.get("names")
    if isinstance(names, (list, tuple)):
        items.extend(str(x).strip() for x in names if str(x).strip())
    elif isinstance(names, str):
        items.extend(x.strip() for x in _DM_RECIPIENT_SPLIT_RE.split(names)
                     if x.strip())
    return list(dict.fromkeys(items))


def describe(rec: dict, detail: bool | None = None) -> str:
    """一句话说清「将要执行什么」，用于确认问句与取消回执。

    `detail=None` 时按会话判定：私聊控制台里说全（收件人 + 正文），
    群里只说「私聊发送一条消息」——与 `tool_evidence._enforce_dm_privacy`
    「私聊成功后群聊只回确认」是同一口径。
    """
    tool = str((rec or {}).get("tool") or "")
    args = (rec or {}).get("args") or {}
    if not isinstance(args, dict):
        args = {}
    if detail is None:
        detail = _is_direct(rec)
    if tool == "send_dm":
        recipients = dm_recipients(args)
        if not detail:
            if len(recipients) > 1:
                return f"私聊发送一条消息（共 {len(recipients)} 人）"
            return "私聊发送一条消息"
        who = "、".join(recipients) if recipients else "对方"
        return f"向{who}私聊发送「{_clip(args.get('text') or args.get('markdown'))}」"
    if tool == "send_group_message":
        body = _clip(args.get("markdown") or args.get("text") or args.get("message"))
        if str(args.get("mention_all") or "").strip().lower() in ("1", "true", "yes"):
            return f"在本群艾特所有人发送「{body}」" if body else "在本群艾特所有人"
        return f"在本群发送「{body}」"
    if tool == "trigger_build":
        return "触发一次 Jenkins 构建"
    return f"执行「{tool or '未知操作'}」"


def is_confirm_question(text: str) -> bool:
    """是否是系统生成的确认问句（协议模板匹配；不是模型正文）。"""
    raw = str(text or "")
    return (CONFIRM_PREFIX in raw and CONFIRM_REPLY_HINT in raw
            and "回复「取消」" in raw)


def strip_confirm_questions(text: str) -> str:
    """从答复里去掉系统生成的确认问句块（质检不拿它里面的收件人数做事实计数）。"""
    return _CONFIRM_QUESTION_BLOCK_RE.sub("", str(text or ""))


def confirm_question(rec: dict) -> str:
    minutes = max(1, DEFAULT_TTL // 60)
    hint = ""
    if str((rec or {}).get("tool") or "") == "send_dm" and not _is_direct(rec):
        hint = "（收件人和正文不在群里复述）"
    return (f"{CONFIRM_PREFIX}{describe(rec)}吗？{hint}\n"
            f"{CONFIRM_REPLY_HINT}，回复「取消」放弃"
            f"（{minutes} 分钟内有效，仅发起人本人确认生效）。")


def _key(chat_id: str, sender_id: str, sender: str) -> str:
    return f"{chat_id}|{sender_id or sender}"


def park(chat_id: str, sender: str, sender_id: str, tool: str, args: dict,
         question: str, fingerprint: str = "", evidence: list | None = None) -> dict:
    """挂起一个待确认写操作。

    返回 {status, question, record}：
    - `parked`：本次挂起成功，`question` 是要发给用户的确认问句；
    - `busy`：同一人还有另一个操作在等确认，**不覆盖**，如实要求先处理完。
      （模型重试同一动作时指纹相同，直接返回同一句问句，不重复追问。）
    """
    key = _key(chat_id, sender_id, sender)
    ids = [{"id": str(e.get("id")), "tool": str(e.get("tool") or "")}
           for e in (evidence or []) if isinstance(e, dict) and e.get("id")][:20]
    rec = {
        "status": "pending", "tool": tool, "args": args or {},
        "question": str(question or ""), "fingerprint": str(fingerprint or ""),
        "chat_id": str(chat_id or ""), "sender": str(sender or ""),
        "sender_id": str(sender_id or ""), "evidence": ids,
        "created_at": time.time(),
    }
    with _STORE.locked():
        old = load(chat_id, sender_id, sender)
        if old and old.get("status") == "pending" and (
                not fingerprint or old.get("fingerprint") != fingerprint):
            return {"status": "busy", "question": (
                f"你还有一个操作在等确认：{describe(old)}。\n"
                f"{CONFIRM_REPLY_HINT}、回复「取消」放弃；处理完这一条我再看新的。"),
                "record": old}
        _STORE.set(key, rec, DEFAULT_TTL)
    return {"status": "parked", "question": confirm_question(rec), "record": rec}


def load(chat_id: str, sender_id: str, sender: str) -> dict | None:
    """取这个人在这条会话里的挂起记录（已过期/不存在返回 None）。"""
    try:
        rec = _STORE.get(_key(chat_id, sender_id, sender))
    except KeyError:
        return None
    return rec if isinstance(rec, dict) else None


def has_live(chat_id: str, sender_id: str, sender: str) -> bool:
    rec = load(chat_id, sender_id, sender)
    return bool(rec and rec.get("status") == "pending")


def chat_pending_others(chat_id: str, sender_id: str) -> list[dict]:
    """同群内**其他人**的 live 挂起项；他人回「确认」时给出准确提示而非「没有待确认」。

    挂起按发起人隔离（key = chat_id|sender_id），发起人本人之外的确认不生效是
    安全设计（不能替别人艾特全群/私聊），但提示必须说清楚是谁发起的。
    """
    prefix = f"{str(chat_id or '')}|"
    sid = str(sender_id or "")
    out: list[dict] = []
    with _STORE.locked():
        for key in list(_STORE.keys()):
            if not key.startswith(prefix):
                continue
            if sid and key[len(prefix):] == sid:
                continue
            try:
                rec = _STORE[key]
            except KeyError:
                continue
            if isinstance(rec, dict) and rec.get("status") == "pending":
                out.append(rec)
    return out


def close(chat_id: str, sender_id: str, sender: str, status: str) -> dict | None:
    """把挂起项收尾（confirmed / cancelled）。保留记录到 TTL 结束，用于回执与防重复确认。"""
    rec = load(chat_id, sender_id, sender)
    if not rec:
        return None
    rec["status"] = str(status)
    _STORE.set(_key(chat_id, sender_id, sender), rec, DEFAULT_TTL)
    return rec


def accepts_bare_reply(chat_id: str, sender_id: str, sender: str, text: str) -> bool:
    """入口层放行规则：这个人有挂起项、且这句话是纯应答 → 允许免 `/`、免 @ 进管线。

    只影响「已经问过确认」的那一个人，并且只在挂起有效期内；其他任何消息
    仍要按各自入口的规则（群聊 @ / 私聊 `/`）触发。
    引用块是别人的上下文（`agent_intent.strip_quoted` 是唯一剥离口径），先剥再判。
    """
    if not has_live(chat_id, sender_id, sender):
        return False
    try:
        from app.intent.agent_intent import strip_quoted
        ask = strip_quoted(text)
    except Exception:
        ask = text
    return bool(ack_kind(ask, pending=True))


def clear_for(chat_id: str, sender_id: str, sender: str) -> bool:
    """结束会话/显式取消时清掉这个人的挂起项；返回是否真清掉了记录。"""
    key = _key(chat_id, sender_id, sender)
    with _STORE.locked():
        try:
            del _STORE[key]
        except KeyError:
            return False
    return True


def clear_all() -> None:
    """测试隔离用：清空全部挂起项。"""
    _STORE.clear()
