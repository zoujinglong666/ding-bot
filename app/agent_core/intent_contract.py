"""结构化意图契约：mode / missingSlots / 定义表 / 统一门禁 / 影子日志。

2026-12-08 新增：
原因：最近多个 badcase 不是“模型看不懂中文”，而是意图、动作模式、缺失槽位
混在一起，工程侧又用 confidence/actionable_plan 反复覆盖，导致
「查看请假」被当成「发起请假」、「吐槽某人」被当成「查档案」。
本模块把语义决策拆成可校验的结构化契约，先影子运行，再逐步接门禁。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from app.agent_core.casual_chat import (
    CASUAL_MODES, CASUAL_MODE_PERSONA, as_slots_dict,
    detect_casual_mode, persona_target, persona_target_is_group,
)

INTENT_CONTRACT_VERSION = "2026-12-08.1"

MODES = {"answer", "execute", "clarify", "confirm", "reject"}
NEXT_ACTION_TO_MODE = {
    "commit": "execute",
    "probe_data": "execute",
    "retrieve_context": "execute",
    "delegate": "execute",
    "ask_clarify": "clarify",
    "abort": "reject",
}

INTENT_DEFINITIONS: dict[str, dict[str, Any]] = {
    "leave_query": {
        "description": "查询已有请假/审批记录，不创建新请假",
        "positive_examples": ["查看我的请假", "我的请假进度", "查一下请假记录"],
        "negative_examples": ["我要请假", "明天请一天病假", "帮我提交调休"],
        "required_slots": [],
        "allowed_modes": {"answer", "execute"},
        "risk": "low",
        "priority": True,
    },
    "leave_create": {
        "description": "发起新的请假申请，必须经过确认才能提交",
        "positive_examples": ["我要请假", "明天请一天病假", "帮我提交调休"],
        "negative_examples": ["查看我的请假", "我的请假进度", "请假流程是什么"],
        "required_slots": ["leave_type", "start", "end"],
        "allowed_modes": {"clarify", "execute", "confirm"},
        "risk": "high",
        "priority": True,
    },
    "chitchat": {
        "description": "闲聊域：寒暄、情绪、吐槽调侃、基于群聊的人物画像",
        "positive_examples": [
            "吐槽一下陈潘", "调侃张三", "今天真累",
            "根据聊天记录分析陈潘的性格画像", "说说张三的沟通风格",
        ],
        "negative_examples": ["查一下陈潘的职位", "陈潘是哪个部门的"],
        "required_slots": [],
        "allowed_modes": {"answer", "execute"},
        "risk": "low",
        "priority": True,
    },
    "work_chat_export": {
        "description": "管理员按指定人和时间范围导出工作相关聊天记录",
        "positive_examples": [
            "导出 2026-12-01 18:30 以后张三的工作聊天记录",
            "列出工作日 18:30 以后我和李四的工作消息",
        ],
        "negative_examples": ["今天谁发言最多", "查一下张三的职位"],
        "required_slots": ["person", "start", "end"],
        "allowed_modes": {"answer", "execute"},
        "risk": "medium",
        "priority": False,
    },
    "document_send": {
        "description": "查找文档并将链接交付到当前会话，区别于只搜索不发送",
        "positive_examples": ["找利益申报文件发群里", "把社保文档发到本群"],
        "negative_examples": ["社保文档在哪", "有没有利益申报文件"],
        "required_slots": ["doc", "target"],
        "allowed_modes": {"clarify", "execute", "answer"},
        "risk": "medium",
        "priority": True,
    },
    "person_profile": {
        "description": "查询通讯录中的人员档案字段",
        "positive_examples": ["陈潘是谁", "查一下张三的职位"],
        "negative_examples": ["根据聊天记录分析性格", "吐槽陈潘"],
        "required_slots": ["target_ref"],
        "allowed_modes": {"clarify", "execute", "answer"},
        "risk": "low",
        "priority": False,
    },
}

GATED_INTENTS = {k for k, v in INTENT_DEFINITIONS.items() if v.get("priority")}
ROUTE_ALIASES = {
    "leave_query": "action",
    "leave_create": "action",
    "document_send": "document_qa",
}

_SLOT_HINTS = {
    "target": (r"(发到|发本群|群里|本群|这里)",),
    "doc": (r"(文档|文件|手册|制度|表格|附件)",),
    "target_ref": (r"(陈潘|张三|李四|邹京龙|[一-龥]{2,4})",),
    "leave_type": (r"(病假|事假|调休|年假)",),
    "start": (r"(明天|今天|后天|\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}日)",),
    "end": (r"(到|至|→)\s*\S+",),
}


def prompt_version(text: str) -> str:
    """提示词 hash：写入 trace，避免只记意图版本却无法复现提示词。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:12]


def normalize_mode(result: dict[str, Any]) -> str:
    """把模型 mode 或旧 next_action 归一成受控模式。"""
    data = result or {}
    raw = str(data.get("mode") or "").strip().lower()
    if raw in MODES:
        return raw
    # 2026-12-08 修复：模型未输出 mode 时，先按意图语义兜底。
    # 原因：影子日志发现 old next_action=commit 会把「用一句话说明你能做什么」
    # 的 chitchat 推成 execute，统一门禁因此错误地要求澄清。
    intent = str(data.get("intent") or "")
    legacy = str(data.get("next_action") or "").strip().lower()
    # 2026-12-21 修复：general/knowledge 的「默认 answer」只是兜底，
    # 不能吞掉模型明确给出的 ask_clarify/abort。此前 general + ask_clarify
    # 在门禁里被归一成 continue，而 intent_layer 又按 need_clarify 判 clarify，
    # 两套裁决互相矛盾（百家姓事故：门禁放行、下游又发澄清且未挂起）。
    if intent in {"chitchat", "general", "knowledge"}:
        if legacy in ("ask_clarify", "abort"):
            return NEXT_ACTION_TO_MODE[legacy]
        return "answer"
    if legacy in NEXT_ACTION_TO_MODE:
        return NEXT_ACTION_TO_MODE[legacy]
    if data.get("plan") or data.get("need_tools"):
        return "execute"
    return "answer"


def infer_missing_slots(intent: str, slots: dict[str, Any] | None,
                        question: str = "") -> list[str]:
    """按意图定义推断缺失槽位；模型没报也要由工程做最小校验。"""
    definition = INTENT_DEFINITIONS.get(intent) or {}
    slots = as_slots_dict(slots)
    q = str(question or "")
    missing: list[str] = []
    # 2026-12-08：闲聊域的“人物画像”子模式需要具体人名，但吐槽/寒暄不需要。
    # 原因：把所有 chitchat 都要求人名会让「今天好累」也被追问。
    if intent == "chitchat" and detect_casual_mode(q, slots) == CASUAL_MODE_PERSONA:
        if not persona_target(q, slots) and not persona_target_is_group(q, slots):
            missing.append("target_ref")
    for slot in definition.get("required_slots") or []:
        value = slots.get(slot)
        aliases = [slot]
        if slot == "target_ref":
            aliases += ["target", "target_name", "person"]
        if slot == "person":
            aliases += ["target_name", "target_ref", "target"]
        if slot == "doc":
            aliases += ["doc_query", "document", "keyword", "topic"]
        if slot == "target":
            aliases += ["channel", "send_to"]
        if any(str(slots.get(a) or "").strip() for a in aliases):
            continue
        hinted = any(re.search(p, q, re.I) for p in _SLOT_HINTS.get(slot, ()))
        if slot == "target" and hinted:
            continue
        # doc 不能靠“文档/文件”这类泛词判定已有：必须模型显式给出具体文档或关键词。
        # 人名/日期这类值若只出现在问题里、还没进 slots，也算缺失：
        # 模型必须显式写出槽位，工程不替它猜。
        missing.append(slot)
    return missing


@dataclass(frozen=True)
class IntentContract:
    """意图阶段的结构化输出契约（typed contract）。

    只保存已校验的字段；下游只读，不再从原始问题文本用正则二次猜意图/范围/子问题。
    """
    intent: str
    mode: str
    sub_questions: tuple[dict, ...] = ()
    scope: str = ""
    plan: tuple[dict, ...] = ()
    missing_slots: tuple[str, ...] = ()
    source: str = ""
    confidence: float = 0.0


def parse_intent_contract(raw: dict[str, Any], question: str = "") -> IntentContract:
    """把模型/规则输出的原始 JSON 解析成唯一的结构化契约。"""
    data = dict(raw or {})
    intent = str(data.get("intent") or "")
    mode = normalize_mode(data)
    try:
        confidence = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    # 延迟导入：agent_intent 在模块加载时导入本模块，函数运行时再回引其归一化助手
    from app.intent.agent_intent import _normalize_plan, _normalize_sub_questions
    from app.agent_core.intent_layer import _question_explicit_scope

    scope = _question_explicit_scope(question) or str(data.get("scope") or "").strip()[:40]
    missing = list(data.get("missingSlots") or []) or infer_missing_slots(
        intent, data.get("slots"), question)
    return IntentContract(
        intent=intent,
        mode=mode,
        sub_questions=tuple(dict(s) for s in _normalize_sub_questions(
            data.get("sub_questions"), question)),
        scope=scope,
        plan=tuple(dict(p) for p in _normalize_plan(data.get("plan"))),
        missing_slots=tuple(str(s) for s in missing),
        source=str(data.get("source") or ""),
        confidence=max(0.0, min(1.0, confidence)),
    )


def apply_intent_contract(result: dict[str, Any], question: str = "") -> dict[str, Any]:
    """给意图结果补 mode/missingSlots/契约字段，不改动原路由字段。"""
    contract = parse_intent_contract(result, question)
    data = dict(result or {})
    intent = str(data.get("intent") or "")
    data["mode"] = contract.mode
    data["sub_questions"] = [dict(s) for s in contract.sub_questions]
    data["plan"] = [dict(p) for p in contract.plan]
    if contract.scope and not str(data.get("scope") or "").strip():
        data["scope"] = contract.scope
    if intent == "chitchat":
        # 反例修复：此前用 setdefault，模型给一个非空脏值（如 "闲聊" / ["social"]）
        # 时会原样透传，违反「casual_mode 只能是受控枚举」的不变量。
        # 现在非法值一律按语义重新推断。
        slots = as_slots_dict(data.get("slots"))
        current = slots.get("casual_mode")
        if not isinstance(current, str) or current not in CASUAL_MODES:
            slots["casual_mode"] = detect_casual_mode(question, slots)
        data["slots"] = slots
    data["missingSlots"] = list(contract.missing_slots)
    data["contractVersion"] = INTENT_CONTRACT_VERSION
    data["intentDefinition"] = {
        "description": (INTENT_DEFINITIONS.get(intent) or {}).get("description", ""),
        "positive_examples": (INTENT_DEFINITIONS.get(intent) or {}).get("positive_examples", []),
        "negative_examples": (INTENT_DEFINITIONS.get(intent) or {}).get("negative_examples", []),
    }
    return data


def decide_gate(result: dict[str, Any], risk: str = "") -> str:
    """统一门禁：返回 continue / clarify / confirm / reject。"""
    data = result or {}
    intent = str(data.get("intent") or "")
    mode = str(data.get("mode") or normalize_mode(data))
    definition = INTENT_DEFINITIONS.get(intent) or {}
    if mode == "reject":
        return "reject"
    if mode not in definition.get("allowed_modes", MODES):
        return "clarify"
    if data.get("missingSlots"):
        return "clarify"
    if mode == "clarify":
        return "clarify"
    # 闲聊即使置信度不高也可以安全回应，不需要用卡片打断用户。
    if intent in {"chitchat", "general"} and mode == "answer":
        return "continue"
    effective_risk = risk or str(definition.get("risk") or "low")
    if effective_risk == "high" and mode == "execute":
        return "confirm"
    try:
        conf = float(data.get("confidence") or 0)
    except (TypeError, ValueError):
        conf = 0.0
    if conf < 0.35:
        return "clarify"
    return "continue"


def route_intent(intent: str) -> str:
    """门禁通过后把新意图映射到现有 handler；新意图名仍保留在 raw 字段。"""
    return ROUTE_ALIASES.get(intent, intent)


def shadow_line(result: dict[str, Any], gate: str) -> str:
    """影子日志：只记录不执行，便于灰度观察模型与规则差异。"""
    data = result or {}
    return (f"[INTENT-SHADOW] intent={data.get('intent') or ''} "
            f"mode={data.get('mode') or normalize_mode(data)} "
            f"missing={','.join(data.get('missingSlots') or []) or '-'} "
            f"gate={gate} version={data.get('contractVersion') or INTENT_CONTRACT_VERSION}")
