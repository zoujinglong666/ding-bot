# -*- coding: utf-8 -*-
"""用现有标注集生成置信度校准表（实测正确率分桶）。

模型自报 confidence 和向量相似度都不是「正确概率」。这里把两者分别
按分数分桶，统计每桶的实际正确率：

- non_vector：规则层（及 LLM 层暂用的同一把尺子）自报置信度 → 实测正确率
- vector：向量路由相似度（只统计真正放行的样本）→ 实测正确率

生成物 app/agent_core/confidence_buckets.json 由 confidence.py 在运行时读取，
并由 evals/check_calibration.py 在 CI 对账，防止改了标注却忘更新校准表。

用法：
    python -X utf8 evals/calibrate_confidence.py            # 打印
    python -X utf8 evals/calibrate_confidence.py --write    # 写回 JSON
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if ROOT not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals import run_evals  # noqa: E402
from evals.dataset import PARAPHRASE_ABSTAIN_CASES, PARAPHRASE_CASES  # noqa: E402
from evals.run_evals import evaluate  # noqa: E402

BOUNDS: tuple[float, ...] = (0.0, 0.5, 0.7, 0.85, 0.9, 0.95, 1.0)
OUT = ROOT / "app/agent_core" / "confidence_buckets.json"


def _index(score: float) -> int:
    for i in range(len(BOUNDS) - 1):
        if BOUNDS[i] <= score < BOUNDS[i + 1]:
            return i
    return len(BOUNDS) - 2  # 1.0 归到最后一桶


def build(rep: dict, score_key: str, *, accepted_only: bool = False,
          skip_general: bool = False) -> list[dict]:
    """按分数分桶统计实测正确率。"""
    hits: list[list[int]] = [[0, 0] for _ in range(len(BOUNDS) - 1)]  # [正确, 总数]
    for d in rep.get("details", []):
        raw = d.get("raw") or {}
        try:
            score = float(raw.get(score_key) or 0.0)
        except (TypeError, ValueError):
            continue
        if accepted_only and (not d.get("pred") or d["pred"] == "（弃权）"):
            continue
        if skip_general and (d.get("pred") == "general" or d.get("gold") == "general"):
            continue
        ok = bool(d.get("ok"))
        slot = hits[_index(score)]
        slot[1] += 1
        slot[0] += int(ok)
    out: list[dict] = []
    for i, (good, total) in enumerate(hits):
        if not total:
            continue
        out.append({"lo": BOUNDS[i], "hi": BOUNDS[i + 1],
                    "accuracy": round(good / total, 4), "n": total})
    return out


def build_all() -> dict:
    # 校准表必须在任何机器上都生成同样的数字：强制走 n-gram（所有后端的最小
    # 公分母），否则本地无 fastembed 与 CI 有 embedding 会生成两张不同的表，
    # check_calibration 永远对不上。embedding 分数高于最高桶时按端点取值。
    original_route = run_evals.route

    def ngram_route(q, **kwargs):
        kwargs["use_embedding"] = False
        return original_route(q, **kwargs)

    run_evals.route = ngram_route
    try:
        # 向量层把改写集也纳入：它衡量的是「放行时有多准」，必须包含
        # n-gram 在长尾问法上的表现，否则校准表会偏乐观。
        vector_gold = evaluate("vector")
        vector_para = evaluate("vector", PARAPHRASE_CASES + PARAPHRASE_ABSTAIN_CASES)
        vector_rep = dict(vector_gold)
        vector_rep["details"] = (vector_gold.get("details") or []) + (
            vector_para.get("details") or [])
        rule_rep = evaluate("rule")
    finally:
        run_evals.route = original_route
    return {
        "version": 1,
        "note": "由 evals/calibrate_confidence.py 从标注集生成，勿手改",
        # 规则兜底：只看规则真正判出具体意图的样本，不能把 general 的
        # 「没认出来」混进来拉低已覆盖意图的可信度。
        "rule": build(rule_rep, "confidence", skip_general=True),
        # 向量相似度：独立标尺，只统计真正放行的样本。
        "vector": build(vector_rep, "score", accepted_only=True),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写回 app/agent_core/confidence_buckets.json")
    args = ap.parse_args()
    table = build_all()
    text = json.dumps(table, ensure_ascii=False, indent=2) + "\n"
    if args.write:
        OUT.write_text(text, encoding="utf-8")
        print(f"[CALIB] 已写入 {OUT}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
