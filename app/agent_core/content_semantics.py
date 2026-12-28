# -*- coding: utf-8 -*-
"""内容语义层：用户文本只允许在这里解释一次。

其它层只消费 ContentSemantics 的结构化字段，不再各自 re.search(question)。
格式解析（JSON/[TOOL]/URL/ID）仍留在执行与投递层。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.intent.agent_intent import (
    MENTION_RE, OTHER_LEADER_RE, PROFILE_RE, SELF_LEADER_RE,
    _ask_text, classify_intent,
)
from app.agent_core.semantic_labels import classify
from app.agent_core.common.words import EXECUTIVE_CLASS_PATTERN
from app.agent_core import time_range
from .intent_layer import IntentDecision, resolve_intent_decision

_PROXY_CMD_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙)\s*)?(?:"
    r"(?P<act>开启|打开|启用|关闭|关掉|禁用)\s*(?:一下)?\s*代聊(?:模式)?"
    r"|代聊(?:模式)?\s*(?P<act2>开启|打开|启用|关闭|关掉|禁用)"
    r"|代聊(?:模式)?\s*(?P<ask>状态|开没开|开了吗)"
    r")\s*[!！。.]?\s*$", re.I)
# 会话免艾特开关：控制「首次 @ 开启会话后，后续同人同群免 @ 续聊」。
# 固定命令（协议解析）只在这里解释一次；状态与执行落点在 reply_bot。
_SESSION_FOLLOWUP_CMD_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙)\s*)?(?:"
    r"(?P<act>开启|打开|启用|关闭|关掉|禁用)\s*(?:一下)?\s*"
    r"(?:(?:会话|后续)\s*)?(?:免艾特|免@|续聊)"
    r"|(?:(?:会话|后续)\s*)?(?:免艾特|免@|续聊)\s*"
    r"(?P<act2>开启|打开|启用|关闭|关掉|禁用)"
    r"|(?:(?:会话|后续)\s*)?(?:免艾特|免@|续聊)\s*"
    r"(?P<ask>状态|开没开|开了吗)"
    r")(?:模式)?\s*[!！。.]?\s*$", re.I)

# 时间措辞与角色词的词表都在 app.agent_core.common.words / app.agent_core.time_range
# 一处维护（2026-12-23 收敛）：这里不再自带第二份时间词表与角色词表。
_TITLE_CLASS_RE = re.compile(EXECUTIVE_CLASS_PATTERN)
# 实现细节探查（_IMPL_PROBE_RE）已迁到 semantic_labels("implementation_probe")：
# 正则「你…架构」会把「公司的组织架构如何运转」误判成探查机器人实现（t9e955e65）。
# 触发构建的意图由模型给定；模型缺失时才按示例语义兜底，不再枚举
# 「构建|打包|发布|jenkins|流水线」——「发布会」这类同词不同义会被误判。
_BUILD_INTENTS = frozenset({
    "trigger_build", "build", "build_status", "build_troubleshoot", "jenkins_log",
})
# 打卡是固定命令（不是语义猜测）：整句只有「打卡/打个卡/上班打卡/帮我打卡」这类
# 纯指令时才命中；带疑问或其它诉求（「今天打卡了吗」「打卡率怎么统计」）一律不抢答。
# 打开的是钉钉官方考勤页，由用户自己点按打卡——机器人不代替本人打卡。
_CLOCK_CMD_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙|我要|我想|我|直接)\s*)?"
    r"(?:(?:今天|现在|上班|下班|考勤)\s*)?"
    r"打(?:个|一下)?卡\s*[!！。.]?\s*$")
_MERGE_CMD_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙)\s*)?"
    r"(?:(?:创建|新建|发起|提交|生成|开|提|合并)\s*(?:一个\s*)?)?"
    r"(?:(?:mr|merge\s*request|合并请求)\s*)?"
    r"(?:把\s*)?(?P<source>[A-Za-z0-9][A-Za-z0-9._/\-]*)"
    r"\s*(?:合并(?:到|至|进)|->|→|=>|into|to|到|至)\s*"
    r"(?P<target>[A-Za-z0-9][A-Za-z0-9._/\-]*)"
    r"\s*(?:分支)?\s*(?:的\s*(?:合并请求|mr|MR))?\s*[!！。.]?\s*$", re.I)
_QUESTION_RE = re.compile(r"([?？]|吗|谁|什么|怎么|多少|几|是否)")
# 结束会话固定命令：整句纯指令才命中，避免「帮我结束会话并总结」被当成命令。
_END_SESSION_CMD_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙)\s*)?"
    r"(?:结束|关闭|退出)\s*(?:当前|本次|这个)?\s*(?:会话|对话)"
    r"\s*[!！。.]?\s*$")
_END_SESSION_CMD = "结束会话"


@dataclass(frozen=True)
class ContentSemantics:
    """用户文本的结构化理解结果。"""
    raw_question: str
    clean_question: str
    intent: str
    raw_intent: str
    scope: str
    command: str
    time_ref: str
    target: str
    answer_shape: str
    action: str
    risk_flags: tuple[str, ...]
    is_media_only: bool
    is_question: bool
    confidence: float
    conflicts: tuple[str, ...]
    rationale: str
    decision: IntentDecision

    def as_log_dict(self) -> dict:
        return {
            "intent": self.intent,
            "raw_intent": self.raw_intent,
            "scope": self.scope,
            "command": self.command,
            "time_ref": self.time_ref,
            "target": self.target,
            "answer_shape": self.answer_shape,
            "action": self.action,
            "risk_flags": list(self.risk_flags),
            "is_media_only": self.is_media_only,
            "conflicts": list(self.conflicts),
        }

    def intent_dict(self) -> dict:
        """给旧 handler 的兼容视图；新代码应只读本对象。"""
        return self.decision.apply_to({"intent": self.raw_intent})


def _detect_command(ask: str, raw_intent: str = "") -> str:
    m = _PROXY_CMD_RE.match(ask)
    if m:
        if m.group("ask"):
            return "proxy:status"
        act = m.group("act") or m.group("act2") or ""
        return "proxy:on" if act in ("开启", "打开", "启用") else "proxy:off"
    m = _SESSION_FOLLOWUP_CMD_RE.match(ask)
    if m:
        if m.group("ask"):
            return "session_followup:status"
        act = m.group("act") or m.group("act2") or ""
        return ("session_followup:on"
                if act in ("开启", "打开", "启用") else "session_followup:off")
    m = _MERGE_CMD_RE.match(ask)
    if m:
        return f"gitlab:mr:{m.group('source')}:{m.group('target')}"
    # 打卡：固定命令，只回打卡入口链接，不在服务端代替考勤。
    if _CLOCK_CMD_RE.match(ask):
        return "attendance:clock"
    if _END_SESSION_CMD_RE.match(ask):
        return "session:end"
    # 构建：先信模型的结构化意图，模型只给 general/action 时才做语义兜底。
    if str(raw_intent or "") in _BUILD_INTENTS:
        return "build"
    if str(raw_intent or "") in ("", "general", "action") and classify(
            ask, "build_request", min_score=0.55, default="no").label == "yes":
        return "build"
    return ""


def fixed_group_command(text: str) -> str:
    """群聊里不 @ 机器人也允许触发的固定命令：只认整句纯指令。

    返回规范化后的指令文本（同时作为 question 入队）；非固定命令返回空串。
    目前只放行「打卡」入口——它是无副作用的只读链接，不触发任何写操作；
    提问与否定句（「今天打卡了吗」「别打卡」）不命中，仍按普通群聊处理。
    """
    clean = MENTION_RE.sub(" ", str(text or "")).strip()
    ask = _ask_text(clean)
    if _CLOCK_CMD_RE.match(ask):
        return ask
    if _END_SESSION_CMD_RE.match(ask):
        return _END_SESSION_CMD
    return ""


def is_session_end_command(text: str) -> bool:
    """是否固定命令「结束会话」（整句纯指令；与 fixed_group_command 同一份正则）。"""
    clean = MENTION_RE.sub(" ", str(text or "")).strip()
    ask = _ask_text(clean)
    return bool(_END_SESSION_CMD_RE.match(ask))


def _slot_target(intent_decision: dict | None) -> str:
    """角色/目标只信模型 slots（schema 结构化字段），工程侧不再按词表猜角色。"""
    if not isinstance(intent_decision, dict):
        return ""
    slots = intent_decision.get("slots") if isinstance(intent_decision.get("slots"), dict) else {}
    for key in ("target", "target_ref", "target_name", "role", "dept", "person"):
        value = str(slots.get(key) or "").strip()
        if value:
            return value[:40]
    return ""


def _detect_target(ask: str) -> str:
    """无模型决策时的结构目标（仅领导/档案问法）；角色语义一律来自 slots."""
    if SELF_LEADER_RE.search(ask):
        return "self_leader"
    if OTHER_LEADER_RE.search(ask):
        return "other_leader"
    if _TITLE_CLASS_RE.search(ask):
        return "leader_class"
    if PROFILE_RE.search(ask):
        return "profile"
    return ""


def _detect_risks(ask: str) -> tuple[str, ...]:
    """安全风险标记：实现细节探查用示例语义判定（公司组织架构/流程不算）。"""
    risks = []
    if ask and len(ask) <= 200 and classify(
            ask, "implementation_probe", min_score=0.65,
            default="no").label == "yes":
        risks.append("implementation_probe")
    return tuple(risks)


def analyze_content(
    question: str,
    evt: dict | None = None,
    sender: str = "",
    sender_id: str = "",
    intent_decision: dict | None = None,
) -> ContentSemantics:
    """把一条用户消息解析成唯一的结构化语义对象。"""
    raw = str(question or "")
    clean = MENTION_RE.sub(" ", raw).strip()
    ask = _ask_text(clean)

    if intent_decision:
        raw_intent = str(intent_decision.get("intent") or "general")
    else:
        raw_intent = str(classify_intent(ask, sender, sender_id).get("intent") or "general")

    decision = resolve_intent_decision(ask, intent_decision or {"intent": raw_intent})
    time_ref = time_range.match_word(ask)
    command = _detect_command(ask, raw_intent)
    action = command or decision.intent
    is_media_only = bool(evt and evt.get("_media_only"))

    return ContentSemantics(
        raw_question=raw,
        clean_question=clean,
        intent=decision.intent,
        raw_intent=raw_intent,
        scope=decision.scope,
        command=command,
        time_ref=time_ref,
        target=_slot_target(intent_decision) or _detect_target(ask),
        answer_shape=decision.answer_shape,
        action=action,
        risk_flags=_detect_risks(ask),
        is_media_only=is_media_only,
        is_question=bool(_QUESTION_RE.search(ask)),
        confidence=decision.confidence,
        conflicts=decision.conflicts,
        rationale=decision.rationale,
        decision=decision,
    )
