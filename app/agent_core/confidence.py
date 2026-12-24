# -*- coding: utf-8 -*-
"""可信置信度校准（阶段 A-2）。

三条标尺互不混用：

- vector：向量相似度 → 由标注集分桶实测的正确率（含改写集）；
- rule：规则兜底置信度 → 由标注集分桶实测的正确率（排除 general 弃权桶）；
- llm：模型自报置信度 → 没有带模型输出的标注集，不能冒充「实测校准过」，
  只施加 prompt 契约的硬上限（无 evidence / 歧义 / 跨层不一致），不再做
  +0.05 / -0.1×n 这类手调加减分。

校准表由 evals/calibrate_confidence.py 生成，evals/check_calibration.py 在 CI 对账。
band 阈值（0.85/0.6）只做观测分层；本模块不产出澄清/路由决策，
语义决策由意图模型的结构化输出（need_clarify / mode / missingSlots）唯一决定。
"""
from __future__ import annotations

import json
from pathlib import Path

BAND_HIGH = "high"
BAND_MID = "mid"
BAND_LOW = "low"
# 向量分桶的最低样本量：低于此值的桶（如 n=6/n=2）不参与校准，
# 否则小样本 100% 命中会把低相似度误召回抬成满分（2026-12-12 事故）。
VECTOR_BUCKET_MIN_N = 20

_HIGH = 0.85
_MID = 0.6


def _clamp(v: float) -> float:
    return max(0.0, min(1.0, v))


# 分桶实测表：由 evals/calibrate_confidence.py 生成，CI 用 check_calibration 对账。
# 三个标尺互不混用：llm=模型自报置信度，rule=规则兜底置信度，vector=向量相似度。
_TABLE_PATH = Path(__file__).with_name("confidence_buckets.json")


def _load_table() -> dict:
    try:
        data = json.loads(_TABLE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, list)}


_TABLE = _load_table()


def calibrated_score(raw: float, scale: str, min_n: int = 0) -> float:
    """把原始分数映射到该标尺上的实测正确率（桶间线性插值）。

    没有校准表时退化为恒等映射，保证离线/缺文件时行为可预期。

    min_n：样本量门槛。低于该样本量的桶是「小样本观测」，不能把 n=6 的
    100% 命中当成确定结论（2026-12-12 向量误放行根因）。过滤小样本桶后
    若 raw 落入未覆盖区间，按下面的「未覆盖保守回落」处理。
    """
    raw = _clamp(raw)
    table = _TABLE.get(scale) or []
    points = sorted(((float(b["lo"]) + float(b["hi"])) / 2,
                      _clamp(float(b["accuracy"]))) for b in table
                     if int(b.get("n") or 0) >= max(1, int(min_n or 0)))
    if not points:
        return raw
    # 低于最低桶下界属于「标注集没覆盖到的区域」，不能套用该桶的高准确率，
    # 保守地回落到原始分数（并压到中档以下）。
    if raw < min(float(b["lo"]) for b in table
                 if int(b.get("n") or 0) >= max(1, int(min_n or 0))):
        return min(raw, _MID)
    if raw <= points[0][0]:
        return points[0][1]
    if raw >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        if x0 <= raw <= x1:
            t = (raw - x0) / (x1 - x0) if x1 > x0 else 0.0
            return _clamp(y0 + t * (y1 - y0))
    return raw


def calibrate(result: dict, *, route_agreement: str | None = None) -> dict:
    """把意图结果校准成可信置信度（纯观测，不产出澄清/执行决策）。

    route_agreement: "agree" | "disagree" | None（未启用向量层）
    返回 {score, band, reasons, candidates}
    """
    if not isinstance(result, dict):
        return {"score": 0.0, "band": BAND_LOW, "reasons": ["invalid_result"],
                "candidates": []}

    source = str(result.get("source") or "")
    reasons: list[str] = []
    evidence = result.get("evidence") or []
    competing = result.get("competing_intents") or []
    ambiguity = result.get("ambiguity") or {}
    next_action = str(result.get("next_action") or "commit")
    slots = result.get("slots") if isinstance(result.get("slots"), dict) else {}
    plan = result.get("plan") if isinstance(result.get("plan"), list) else []

    try:
        raw = float(result.get("confidence") or 0.0)
    except (TypeError, ValueError):
        raw = 0.0
        reasons.append("confidence_unparsable")

    if source == "vector":
        # 向量标尺：相似度不是正确概率，走独立的实测分桶表。
        reasons.append(f"vector_similarity={raw:.3f}")
        adjusted = raw
        margin = result.get("route_margin")
        if margin is not None and float(margin) < 0.06:
            adjusted = min(adjusted, _MID)
            reasons.append("margin_too_small")
        # 向量分桶由标注集生成：低分区间 n=6 时曾把相似度直接当 100% 正确率，
        # 0.657 的误召回因此拿到满分、放行快路径。样本不足的桶一律不采信。
        score = calibrated_score(adjusted, "vector", min_n=VECTOR_BUCKET_MIN_N)
        reasons.append(f"scale=vector calibrated={score:.3f} min_n={VECTOR_BUCKET_MIN_N}")
    elif source in ("rule-fallback", "rate-limit"):
        # 规则兜底标尺：规则置信度本身来自 Laplace 平滑实测，不再额外手调上限。
        score = calibrated_score(raw, "rule")
        reasons.append(f"scale=rule calibrated={score:.3f}")
    else:
        # LLM 标尺：信号只做「硬上限」，不再做 +0.05 / -0.1×n 的手调加减分；
        # 最终分数由分桶实测正确率决定。
        adjusted = raw
        # evidence_required 由意图归一化层结构化给出：开放问题不需要逐字引用原文，
        # 只有人员/文档/构建这类事实意图才施加硬上限。缺省 True 保持旧行为。
        if not evidence and bool(result.get("evidence_required", True)):
            adjusted = min(adjusted, 0.5)
            reasons.append("no_verifiable_evidence")
        else:
            reasons.append(f"evidence={len(evidence)}")
        if competing:
            weak = [c for c in competing
                    if not isinstance(c, dict) or not str(c.get("why_rejected") or "").strip()]
            if weak:
                reasons.append(f"weak_competing={len(weak)} (不加分)")
            else:
                reasons.append(f"competing={len(competing)} (理由明确，不加分)")
        amb_type = str(ambiguity.get("type") or "none")
        if amb_type not in ("none", ""):
            adjusted = min(adjusted, 0.7)
            reasons.append(f"ambiguity={amb_type}")
        if route_agreement == "disagree":
            adjusted = min(adjusted, _MID)
            reasons.append("route_disagree")
        elif route_agreement == "agree":
            reasons.append("route_agree (不加分)")
        # 模型声明了内容取证需求却没给任何工具步骤：高置信不可信
        # （2026-12-23 t2e5bcd0d content_need=summary 却零工具、凭空编造）。
        content_need = str(slots.get("content_need") or "").strip().lower()
        if content_need in ("summary", "transcript", "creative") and not plan:
            adjusted = min(adjusted, _MID)
            reasons.append("content_evidence_without_plan")
        # LLM 自报置信度没有带模型输出的标注集，不能假装「实测校准过」：
        # 保留原始数值并施加上面的硬上限，与向量/规则两条实测标尺分开。
        score = _clamp(adjusted)
        reasons.append(f"scale=llm self_report={score:.3f}")

    score = _clamp(score)
    band = BAND_HIGH if score >= _HIGH else BAND_MID if score >= _MID else BAND_LOW

    candidates = [str(c.get("intent") or "") for c in competing
                  if isinstance(c, dict) and c.get("intent")]
    weak_count = len([c for c in competing
                      if not isinstance(c, dict) or not str(c.get("why_rejected") or "").strip()])
    # 可执行性与 model 选择只作为观测记录写进 reasons；是否澄清由意图模型
    # 的结构化输出（need_clarify / mode / missingSlots）唯一决定。
    actionable_keys = ("action", "role", "dept", "doc")
    actionable = bool(plan) and isinstance(slots, dict) and any(
        str(slots.get(k) or "").strip() for k in actionable_keys)
    if actionable:
        reasons.append("actionable_plan")
    elif bool(plan) and isinstance(slots, dict) and any(
            str(slots.get(k) or "").strip() for k in ("person", "target")):
        reasons.append("person_only_plan_not_actionable")
    if next_action == "abort" and actionable:
        reasons.append("abort_not_overridden_by_plan")
    return {"score": round(score, 4), "band": band, "reasons": reasons,
            "candidates": candidates}
