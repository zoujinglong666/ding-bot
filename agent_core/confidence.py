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
            penalty = min(0.2, 0.1 * len(competing))
            score -= penalty
            reasons.append(f"competing={len(competing)} (-{penalty:.2f})")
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

    candidates = [str(c.get("intent") or "") for c in competing if c.get("intent")]
    # 模型明确 next_action=commit 表示它已完成判断并选择执行，校准层只能压低
    # 置信度、收窄工具，不能反过来推翻决策去挂卡片——否则点选澄清后模型答
    # commit 仍被「多候选 + band=mid」强制澄清，形成无限循环。
    should_clarify = bool(
        band == BAND_LOW
        or next_action in ("ask_clarify", "abort")
        or (len(candidates) >= 2 and score < _HIGH and next_action != "commit")
    )
    if should_clarify:
        reasons.append(f"clarify(next={next_action},band={band})")
    return {"score": round(score, 4), "band": band, "reasons": reasons,
            "should_clarify": should_clarify, "candidates": candidates}
