# -*- coding: utf-8 -*-
"""可信置信度校准（阶段 A-2）。

模型自报的 confidence 不可靠，这里把它降级为「一个信号」，
用可核验的外部信号重新校准：

- evidence：quote 是否逐字来自输入（已在归一化阶段过滤）
- competing_intents：模型自己承认存在竞争意图
- ambiguity：模型声明的歧义类型
- next_action：模型自己要求澄清/放弃
- route_agreement：向量路由层与模型的判断是否一致（跨层交叉验证）

向量路由层的相似度直接作为置信度（不依赖模型自报）。
"""
from __future__ import annotations

BAND_HIGH = "high"
BAND_MID = "mid"
BAND_LOW = "low"

_HIGH = 0.85
_MID = 0.6


def _clamp(v: float) -> float:
    return max(0.0, min(1.0, v))


def calibrate(result: dict, *, route_agreement: str | None = None) -> dict:
    """把意图结果校准成可信置信度。

    route_agreement: "agree" | "disagree" | None（未启用向量层）
    返回 {score, band, reasons, should_clarify, candidates}
    """
    if not isinstance(result, dict):
        return {"score": 0.0, "band": BAND_LOW, "reasons": ["invalid_result"],
                "should_clarify": True, "candidates": []}

    source = str(result.get("source") or "")
    reasons: list[str] = []
    evidence = result.get("evidence") or []
    competing = result.get("competing_intents") or []
    ambiguity = result.get("ambiguity") or {}
    next_action = str(result.get("next_action") or "commit")
    # 没有拒绝理由的备选说明模型只是「列出了可能性」，并没有真正排除它；
    # 这类弱竞争不能靠一句 next_action=commit 就放行，否则多候选歧义会被静默执行。
    weak_competing = [c for c in competing
                      if not isinstance(c, dict)
                      or not str(c.get("why_rejected") or "").strip()]
    weak_candidates = [str(c.get("intent") or "") for c in weak_competing
                       if isinstance(c, dict) and str(c.get("intent") or "").strip()]

    if source == "vector":
        # 向量层：相似度本身即可信，不采信模型自报
        score = float(result.get("confidence") or 0.0)
        reasons.append(f"vector_similarity={score:.3f}")
        margin = result.get("route_margin")
        if margin is not None and float(margin) < 0.06:
            score = min(score, _MID)
            reasons.append("margin_too_small")
    else:
        try:
            score = float(result.get("confidence") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
            reasons.append("confidence_unparsable")
        if not evidence:
            score = min(score, 0.5)
            reasons.append("no_verifiable_evidence")
        else:
            reasons.append(f"evidence={len(evidence)}")
        if competing:
            # competing_intents 是模型「已经排除」的备选并附了拒绝理由，
            # 只给理由空泛的备选扣分；有明确区分依据的不该反过来惩罚判断。
            penalty = min(0.2, 0.1 * len(weak_competing))
            if penalty:
                score -= penalty
                reasons.append(f"weak_competing={len(weak_competing)} (-{penalty:.2f})")
            else:
                reasons.append(f"competing={len(competing)} (理由明确，不扣分)")
        amb_type = str(ambiguity.get("type") or "none")
        if amb_type not in ("none", ""):
            score = min(score, 0.7)
            reasons.append(f"ambiguity={amb_type}")
        if source in ("rule-fallback", "rate-limit"):
            score = min(score, 0.75)
            reasons.append(f"source={source}")

    if route_agreement == "disagree":
        score = min(score, _MID)
        reasons.append("route_disagree")
    elif route_agreement == "agree":
        score = _clamp(score + 0.05)
        reasons.append("route_agree (+0.05)")

    score = _clamp(score)
    band = BAND_HIGH if score >= _HIGH else BAND_MID if score >= _MID else BAND_LOW

    candidates = [str(c.get("intent") or "") for c in competing
                  if isinstance(c, dict) and c.get("intent")]
    # 可执行性优先于形式标签：模型给出执行 plan 与「动作/领域」槽位时，说明它
    # 确实知道怎么做，形式上的 ask_clarify / missing_slot 不应触发卡片。
    # 但 person/target 只是指代对象，不代表知道做什么——「吐槽一下某人」也会
    # 填人名 + 一个查资料的 plan，不能因此跳过澄清（否则低质量意图直达执行）。
    slots = result.get("slots") or {}
    plan = result.get("plan") or []
    actionable_keys = ("action", "role", "dept", "doc")
    actionable = bool(plan) and isinstance(slots, dict) and any(
        str(slots.get(k) or "").strip() for k in actionable_keys)
    if actionable:
        reasons.append("actionable_plan")
    elif bool(plan) and isinstance(slots, dict) and any(
            str(slots.get(k) or "").strip() for k in ("person", "target")):
        reasons.append("person_only_plan_not_actionable")
    # commit 表示模型已选择执行；actionable 表示它已经给出可执行方案。
    # 两者都不该被校准层推翻去挂卡，否则同一问题会先出卡片、再出答案。
    # 2026-12-08 修复：abort 永远停止，不再被 actionable_plan 覆盖。
    # 原因：实测 confidence=0 + abort + plan + action 槽位仍会 should_clarify=False，
    # 校准层把“明确放弃”误升级成“可执行”，可能触发本不该发生的只读查询/写操作。
    if next_action == "abort" and actionable:
        reasons.append("abort_not_overridden_by_plan")
    should_clarify = next_action == "abort" or bool(
        (band == BAND_LOW and not actionable)
        # 2026-12-08 清理：abort 已由上一行强制停止，不再重复参与通用判断；
        # 缺槽/模式门禁统一由 intent_contract.decide_gate 负责，这里只保留校准观测。
        or (next_action == "ask_clarify" and not actionable)
        or (len(candidates) >= 2 and score < _HIGH
            and next_action != "commit" and not actionable)
        # 两个及以上候选没有任何拒绝理由时，commit 只是「模型说了算」，
        # 不足以证明它真的排除了歧义；可执行方案才是放行依据。
        or (len(weak_candidates) >= 2 and score < _HIGH and not actionable)
    )
    if should_clarify:
        reasons.append(f"clarify(next={next_action},band={band})")
    return {"score": round(score, 4), "band": band, "reasons": reasons,
            "should_clarify": should_clarify, "candidates": candidates}
