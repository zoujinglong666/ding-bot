# -*- coding: utf-8 -*-
"""向量召回准入校验层：决定「这次相似度能不能被采信」。

设计边界（2026-12-12 事故教训）：
- 向量层（semantic_router）只负责召回与打分，本层不重算相似度、不调模型；
- 本层是 accepted 结果的唯一准入裁决点：allow 才保留跳过 LLM 的延迟收益，
  defer 把决策交回 classify_intent_llm 并让 route_agreement 参与置信度校准；
- 判断依据全部来自已有结构化事实（示例检索、范围判定、route 证据），
  不新增关键词/正则补丁，不在任何 handler 里复制判断（AGENTS.md I5）。

主链位置：route() 之后、_intent_from_route() 之前。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agent_core.capabilities import capability, resolve_capability
from app.agent_core.intent_exemplars import _best_per_intent
from app.agent_core.intent_layer import has_external_scope, _question_explicit_scope
from app.tools.tool_evidence import chat_evidence_need

ALLOW = "allow"
DEFER = "defer"
CLARIFY = "clarify"
CONTENT_EVIDENCE_REASON = "content_evidence_required"
LOW_CONFIDENCE_REASON = "vector_low_confidence"
MODEL_SEMANTICS_REASON = "model_semantics_required"
SESSION_FOLLOWUP_REASON = "session_followup_requires_model"

# 向量层只召回候选、不裁决意图：低于此分数或 top1/top2 几乎并列时，
# 相似度不足以支撑「跳过意图大模型」。高置信命中仍保留快路径的延迟收益，
# 这里只收紧门禁，不拆除确定性快路径（AGENTS.md I5）。
MIN_ADMIT_SCORE = 0.75
MIN_ADMIT_MARGIN = 0.06


@dataclass(frozen=True)
class AdmissionVerdict:
    action: str
    reason: str
    evidence: dict = field(default_factory=dict)


def _mode_conflict(question: str, vr: dict) -> tuple[bool, dict]:
    """动作模式一致性：最像的标注示例与向量 top 意图不同类 → 不可信。

    复用 intent_exemplars 的标注示例（唯一数据源），不新建关键词表。
    「群里每个人艾特一遍」最像 action，「群里几个人」最像 group_members，
    两者动作模式不同；若向量拿后者回答前者，必须 defer 给模型复核。
    """
    intent = str(vr.get("intent") or "")
    scored = _best_per_intent(question)
    if not scored:
        return False, {}
    top_score, top_intent, top_example = scored[0]
    if top_intent == intent:
        return False, {"top_example": top_example, "top_intent": top_intent,
                       "top_score": top_score}
    # 标注示例是同一套规则算分：top 意图明显领先向量意图时，
    # 说明向量召回与人工标注的语义归属冲突，交回模型复核。
    vector_score = next((s for s, i, _ in scored if i == intent), 0.0)
    detail = {"top_example": top_example, "top_intent": top_intent,
              "top_score": top_score, "vector_intent": intent,
              "vector_label_score": vector_score}
    if top_score - vector_score >= 0.05:
        return True, detail
    return False, detail


def _scope_conflict(question: str, vr: dict) -> tuple[bool, dict]:
    """范围一致性：问题原文明确写的范围与向量意图的固有范围冲突 → 不可信。

    semantic_router.guard_reason 已拦外部话题；本层作为 accepted 的唯一准入点
    独立保留该校验，避免将来新增 backend 绕过 guard 时直接放行。
    """
    explicit = _question_explicit_scope(question)
    if not explicit:
        return False, {}
    intent = str(vr.get("intent") or "")
    vector_scope = ("org" if intent == "whole_org" else
                    "group" if intent in ("speaker_stats", "unspoken",
                                          "group_members", "redpacket") else "")
    if has_external_scope(question) and vector_scope and vector_scope != "external":
        return True, {"explicit_scope": explicit, "vector_scope": vector_scope}
    if explicit in ("org", "dept") and vector_scope == "group":
        return True, {"explicit_scope": explicit, "vector_scope": vector_scope}
    return False, {"explicit_scope": explicit, "vector_scope": vector_scope}


def agreement_eligible_after_admission(vr: dict, admission: AdmissionVerdict) -> bool:
    """向量结果是否可用于校准模型置信度。

    只有「向量层自己弃权、且分数够」才提供弱参考（它看到了信号但不敢确定）。
    一旦准入层 DEFER，说明该向量结果已被判定不可信，不能再用它反过来
    压低模型的正确判断——否则一个低置信的错误意图会把模型置信度从 0.7
    压到 0.6（2026-12-14 审查实测）。高置信 ALLOW 时直接采用，无需校准。
    """
    if not vr or vr.get("accepted") or admission.action != DEFER:
        return False
    from app.agent_core import semantic_router  # 延迟导入，避免模块循环依赖
    return semantic_router.agreement_eligible(vr)


def check(question: str, vr: dict, calibrated: dict | None = None,
          *, session_followup: bool = False) -> AdmissionVerdict:
    """向量 accepted 结果的唯一准入裁决。

    低分或歧义命中不跳过意图大模型：向量只负责召回，不负责裁决。
    分数/MARGIN 足够高时才保留快路径（I5：收紧门禁，不拆除确定性快路径）。
    活跃会话追问必须交回模型：向量只能给意图名，给不出
    session_control（继续追问 / 收尾回执 / 转去跟群友说话时静默结束会话）。
    """
    if not vr or not vr.get("accepted"):
        return AdmissionVerdict(DEFER, "vector_not_accepted")

    q = str(question or "").strip()
    # 向量召回的标签统一按能力口径归一：tag 仅留作观测，判定走已登记能力。
    cap = resolve_capability(vr.get("intent") or "")
    vr_cap = {**vr, "intent": cap or vr.get("intent")} if cap else vr
    evidence: dict = {"intent": vr.get("intent"), "capability": cap,
                      "score": vr.get("score"), "margin": vr.get("margin"),
                      "matched_example": vr.get("matched_example")}
    if session_followup:
        evidence["session_trigger"] = "followup"
        return AdmissionVerdict(DEFER, SESSION_FOLLOWUP_REASON, evidence)

    # 不能只靠向量相似度：内容型问题（总结/画像/按发言创作/查原话）需要模型
    # 理解真实诉求，向量命中 speaker_stats 也不跳过 classify_intent_llm。
    # 这条比低置信更具体，先判才能让 defer 理由保留可观测性。
    need = chat_evidence_need(q, vr)
    if need.mode == "transcript":
        evidence["content_evidence"] = {
            "mode": need.mode, "target": need.target, "reason": need.reason,
        }
        return AdmissionVerdict(DEFER, CONTENT_EVIDENCE_REASON, evidence)

    # 依赖模型语义槽位的路由型能力（角色/部门/成员子集/关系等）：向量只给意图名，
    # 给不出 slots；跳过意图模型会让确定性 handler 用猜的/缺失的槽位作答。
    # 这类能力在能力注册表声明 vector_route=False，准入层统一 defer 给模型。
    cap_spec = capability(cap or "")
    if cap_spec is not None and not cap_spec.vector_route:
        evidence["vector_route"] = {
            "capability": cap_spec.name, "reason": "model_slots_required",
        }
        return AdmissionVerdict(DEFER, MODEL_SEMANTICS_REASON, evidence)

    # 低置信或 top1/top2 咬得太近：向量自己都不确定，不能替模型裁决。
    # 2026-12-14 事故：「回顾一下今天群里聊了哪些话题」0.65 分 / 0.02 margin
    # 被当成「当前群一共多少人」，跳过模型直接答群成员列表。
    try:
        score = float(vr.get("score") or 0.0)
        margin = float(vr.get("margin") or 0.0)
    except (TypeError, ValueError):
        score, margin = 0.0, 0.0
    if score < MIN_ADMIT_SCORE or margin < MIN_ADMIT_MARGIN:
        evidence["admission"] = {"score": score, "margin": margin,
                                 "min_score": MIN_ADMIT_SCORE,
                                 "min_margin": MIN_ADMIT_MARGIN}
        return AdmissionVerdict(DEFER, LOW_CONFIDENCE_REASON, evidence)

    conflicts, detail = _scope_conflict(q, vr_cap)
    evidence["scope"] = detail
    if conflicts:
        return AdmissionVerdict(DEFER, "scope_conflict", evidence)

    conflicts, detail = _mode_conflict(q, vr_cap)
    evidence["modes"] = detail
    if conflicts:
        return AdmissionVerdict(DEFER, "action_mode_conflict", evidence)

    return AdmissionVerdict(ALLOW, "accepted", evidence)
