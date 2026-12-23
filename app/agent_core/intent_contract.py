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

from app.agent_core import capabilities
from app.agent_core.casual_chat import CASUAL_MODES, as_slots_dict, detect_casual_mode
from app.agent_core.capabilities import MODES, definitions_view
from app.agent_core.common.text import strip_quoted
from app.agent_core.intent_exemplars import INTENT_EXEMPLARS, INTENT_HINTS

INTENT_CONTRACT_VERSION = "2026-12-22.2"

# MODES 来自能力注册表（与 capabilities.MODES 同一个对象，避免两处枚举漂移）。
NEXT_ACTION_TO_MODE = {
    "commit": "execute",
    "probe_data": "execute",
    "retrieve_context": "execute",
    "delegate": "execute",
    "ask_clarify": "clarify",
    "abort": "reject",
}

INTENT_DEFINITIONS: dict[str, dict[str, Any]] = {
    # 行为元数据来自能力注册表（唯一声明处），
    # 说明与正例来自提示词示例表（唯一示例来源），两处不再各留一份。
    name: {
        **meta,
        "description": INTENT_HINTS.get(name, ""),
        "positive_examples": list(INTENT_EXEMPLARS.get(name, ())),
    }
    for name, meta in definitions_view().items()
}

GATED_INTENTS = {k for k, v in INTENT_DEFINITIONS.items() if v.get("priority")}

# ── 语义层 / 确定性层的分界线（2026-12-22，P1）──────────────────────────
# 判定口径见 docs/ARCHITECTURE_REVIEW.md §3：
#   这件事答错会不会造成「事实造假 / 隐私 / 越权 / 资损」？
#     会 → 归确定性层：工程守住必填槽位，缺了就澄清（写操作、导出、发送）。
#     不会 → 归语义层：由模型的 need_clarify / mode 决定，工程不许用规则再猜一次。
# 反例（2026-12-22）：工程见 chitchat / person_profile 没填 target_ref 就硬判缺槽，
# 于是「陈潘这个人你觉得怎么样 给他打分」被反问「请补充：具体人名」——
# 模型其实已经理解，工程又用一条更差的规则重判一次并覆盖它（病灶 A）。
# 判定实现在 app.agent_core.capabilities（能力注册表），这里只是契约层的读取口。
SAFETY_CRITICAL_RISKS = frozenset({"high", "medium"})


def safety_critical_intent(intent: str) -> bool:
    """该意图的必填槽位是否由工程强制校验（确定性层唯一裁决点）。

    true  → infer_missing_slots 会判缺槽，decide_gate 会因此强制澄清。
    false → 缺槽与要不要反问一律归模型；工程只在模型明确要澄清时才澄清。
    """
    return capabilities.safety_critical(intent)


ROUTE_ALIASES = {
    "leave_query": "action",
    "leave_create": "action",
    "document_send": "document_qa",
}

_SLOT_HINTS = {
    "target": (r"(发到|发本群|群里|本群|这里)",),
    "doc": (r"(文档|文件|手册|制度|表格|附件)",),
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
    """按意图定义推断缺失槽位；只有安全关键意图才由工程做强制校验。

    2026-12-22（P1，docs/ARCHITECTURE_REVIEW.md 病灶 A）：
    低风险意图（chitchat / person_profile / leave_query 等）不再硬判缺槽。
    模型没把槽位写进结构化输出，不等于用户没说；模型也没要求澄清时，
    工程不许替它反问——那会用一条更差的规则覆盖模型已经正确的理解。
    写操作 / 隐私导出 / 发送类意图仍然由工程守住必填槽位（确定性层）。
    """
    if not safety_critical_intent(intent):
        return []
    definition = INTENT_DEFINITIONS.get(intent) or {}
    slots = as_slots_dict(slots)
    q = str(question or "")
    missing: list[str] = []
    # 2026-12-22（P1）：原先这里还有一条「chitchat+画像 ⇒ 缺 target_ref」的硬判，
    # 它已被上面的安全关键边界接管（chitchat 属低风险 → 工程不再猜语义），
    # 因此删除，避免同一个判断在两处并存。画像缺人名由 handler 层如实让位。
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


# ── 子问题合法性（契约层唯一裁决点）──────────────────────────────────────
# 模型偶尔把示例里的筛选词搬进子问题（用户没问「女运维」，子问题却写成
# 「我们部门有哪些女运维」），或把引用块里别人的诉求当成本轮诉求。
# 这两类都是同一个判断：**模型给的这条子问题是不是用户真要的**。
#
# 归属契约层（而不是意图层或覆盖层）：
#   · 意图层只负责产出模型的理解，不自己再判一次语义；
#   · multi_task 升级（intent_layer）与覆盖缺口（delivery/coverage）读的
#     都是契约层校验后的子问题清单 → 这条判断全仓只有一处。
# 放覆盖层不行：覆盖阶段在 multi_task 升级之后，被编造的子问题会先变成一个
# 独立待答任务，答复里就会出现用户从没提过的条件（「女运维」被当成本轮诉求）。
INVENTED_FILTER_WORDS = ("男", "女", "今天", "昨天", "本周", "上周", "本月")


def invents_filter(text: str, question: str) -> bool:
    """子问题凭空多出原文没有的强筛选词 → 判定为编造。"""
    q = str(question or "")
    return any(w in str(text or "") and w not in q for w in INVENTED_FILTER_WORDS)


def quotes_only(text: str, question: str) -> bool:
    """子问题只出现在引用块里、本轮诉求没提 → 那是被引用内容的诉求，不是本轮的。"""
    text = str(text or "").strip()
    if not text:
        return False
    ask = strip_quoted(question)
    if ask == str(question or "").strip():
        return False  # 没有引用块
    return text in str(question or "") and text not in ask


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
    # 工程判出的缺槽只在安全关键意图上强制澄清（写操作/导出/发送）；
    # 其余意图的澄清权归模型：模型 need_clarify / mode=clarify 才澄清，
    # 工程不许用「我猜你缺槽位」覆盖模型已经给出的理解（2026-12-22 P1）。
    if data.get("missingSlots") and safety_critical_intent(intent):
        return "clarify"
    if mode == "clarify":
        return "clarify"
    # 闲聊即使置信度不高也可以安全回应，不需要用卡片打断用户。
    if intent in {"chitchat", "general"} and mode == "answer":
        return "continue"
    effective_risk = risk or str(definition.get("risk") or "low")
    if effective_risk == "high" and mode == "execute":
        return "confirm"
    return "continue"


def route_intent(intent: str) -> str:
    """门禁通过后把新意图映射到现有 handler；新意图名仍保留在 raw 字段。"""
    return ROUTE_ALIASES.get(intent, intent)


def shadow_line(result: dict[str, Any], gate: str) -> str:
    """影子日志：只记录不执行，便于灰度观察模型与规则差异。

    P2 续：额外记录能力直出的观测值——
    · cap：要用的能力（空 = 模型没给能力，仍走意图标签）；
    · cap_mismatch：能力覆盖了意图标签（1 = 两条裁决不一致，需人工看）；
    · cap_conflict：被丢弃的未登记能力。
    这三个字段是「能不能从提示词里删掉意图标签枚举」的判断依据。
    """
    data = result or {}
    cap = str(data.get("capability") or "")
    mismatch = "1" if data.get("intent_raw") else "0"
    conflict = str(data.get("capability_conflict") or "")
    return (f"[INTENT-SHADOW] intent={data.get('intent') or ''} "
            f"cap={cap or '-'} cap_mismatch={mismatch} cap_conflict={conflict or '-'} "
            f"mode={data.get('mode') or normalize_mode(data)} "
            f"missing={','.join(data.get('missingSlots') or []) or '-'} "
            f"gate={gate} version={data.get('contractVersion') or INTENT_CONTRACT_VERSION}")
