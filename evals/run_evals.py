# -*- coding: utf-8 -*-
"""意图评测：按意图统计准确率/召回率，并对路由层设门槛。

用法：
    python -X utf8 evals/run_evals.py --layer vector
    python -X utf8 evals/run_evals.py --layer rule
    python -X utf8 evals/run_evals.py --layer llm        # 需要模型额度
    python -X utf8 evals/run_evals.py --layer vector --min-precision 0.95

门槛不达标时退出码为 1。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agent_core.semantic_router import SAFE_ROUTE_INTENTS, route  # noqa: E402
from evals.dataset import (GOLD_CASES, PARAPHRASE_ABSTAIN_CASES,  # noqa: E402
                           PARAPHRASE_CASES)


def _predict_vector(q: str) -> tuple[str | None, dict]:
    r = route(q)
    return (r["intent"] if r["accepted"] else None), r


def _predict_rule(q: str) -> tuple[str | None, dict]:
    from agent_intent import classify_intent
    d = classify_intent(q)
    return str(d.get("intent") or ""), d


def _predict_llm(q: str) -> tuple[str | None, dict]:
    import reply_bot
    d = asyncio.run(reply_bot.classify_intent_llm(
        q, "评测", "eval-oid", deadline=time.time() + 60))
    return str(d.get("intent") or ""), d


PREDICTORS = {"vector": _predict_vector, "rule": _predict_rule, "llm": _predict_llm}


def evaluate(layer: str, cases: list[dict] | None = None) -> dict:
    predict = PREDICTORS[layer]
    per: dict[str, dict[str, int]] = {}
    details: list[dict] = []
    abstain = 0
    abstain_ok = 0
    wrong_accept: list[dict] = []
    backends: dict[str, int] = {}

    for case in (cases if cases is not None else GOLD_CASES):
        gold = case["intent"]
        expect_abstain = bool(case.get("expect_abstain"))
        # 「必须弃权」样本只对向量路由层有意义，其它层跳过
        if expect_abstain and layer != "vector":
            continue
        pred, raw = predict(case["q"])
        if pred is None:
            abstain += 1
        backend = str((raw or {}).get("backend") or "")
        if backend:
            backends[backend] = backends.get(backend, 0) + 1
        if expect_abstain:
            if pred:
                wrong_accept.append({"q": case["q"], "gold": gold, "pred": pred,
                                     "note": case.get("note", "")})
            else:
                abstain_ok += 1
            details.append({"q": case["q"], "gold": f"{gold}（应弃权）",
                            "pred": pred or "（弃权）",
                            "ok": pred is None, "raw": raw})
            continue
        stat = per.setdefault(gold, {"tp": 0, "fp": 0, "fn": 0})
        if pred == gold:
            stat["tp"] += 1
        else:
            stat["fn"] += 1
            if pred:
                per.setdefault(pred, {"tp": 0, "fp": 0, "fn": 0})["fp"] += 1
        details.append({"q": case["q"], "gold": gold, "pred": pred or "（弃权）",
                        "ok": pred == gold, "raw": raw})

    metrics = {}
    for intent, s in per.items():
        tp, fp, fn = s["tp"], s["fp"], s["fn"]
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        metrics[intent] = {"tp": tp, "fp": fp, "fn": fn,
                           "precision": round(precision, 4),
                           "recall": round(recall, 4), "f1": round(f1, 4)}
    total = len(details)
    correct = sum(1 for d in details if d["ok"])
    return {"layer": layer, "total": total, "correct": correct,
            "accuracy": round(correct / total, 4) if total else 0.0,
            "abstain": abstain, "abstain_rate": round(abstain / total, 4) if total else 0.0,
            "abstain_ok": abstain_ok, "metrics": metrics, "details": details,
            "wrong_accept": wrong_accept, "backends": backends}


def evaluate_paraphrase(layer: str = "vector") -> dict:
    """改写集：度量 embedding 的泛化增量（n-gram 覆盖不到的句子）。"""
    return evaluate(layer, PARAPHRASE_CASES + PARAPHRASE_ABSTAIN_CASES)


def render(rep: dict, min_precision: float, min_accuracy: float) -> str:
    lines = [f"# 意图评测报告（layer={rep['layer']}）", ""]
    lines.append(f"- 样本数：{rep['total']}")
    lines.append(f"- 命中：{rep['correct']}（accuracy={rep['accuracy']}）")
    lines.append(f"- 弃权：{rep['abstain']}（abstain_rate={rep['abstain_rate']}）")
    if rep["layer"] == "vector":
        lines.append(f"- 应弃权且正确弃权：{rep['abstain_ok']}")
        lines.append(f"- 错误放行（应弃权却被 accepted）：{len(rep['wrong_accept'])}")
        backends = rep.get("backends") or {}
        if backends:
            lines.append("- 决策后端分布："
                         + "，".join(f"{k}={v}" for k, v in sorted(backends.items())))
    lines += ["", "## 每意图准确率 / 召回率", "",
              "| 意图 | TP | FP | FN | precision | recall | F1 |",
              "|---|---|---|---|---|---|---|"]
    for intent, m in sorted(rep["metrics"].items()):
        lines.append(f"| {intent} | {m['tp']} | {m['fp']} | {m['fn']} | "
                     f"{m['precision']} | {m['recall']} | {m['f1']} |")
    lines += ["", "## 逐条结果", "", "| 问题 | 真值 | 预测 | 结果 |", "|---|---|---|---|"]
    for d in rep["details"]:
        lines.append(f"| {d['q']} | {d['gold']} | {d['pred']} | "
                     f"{'OK' if d['ok'] else 'MISS'} |")
    if rep["wrong_accept"]:
        lines += ["", "## 错误放行明细（阻断项）", ""]
        for w in rep["wrong_accept"]:
            lines.append(f"- 「{w['q']}」真值={w['gold']} 却被路由为 {w['pred']}"
                         + (f"（{w['note']}）" if w["note"] else ""))
    return "\n".join(lines)


def gate(rep: dict, min_precision: float, min_accuracy: float,
         extra_reports: list[dict] | None = None) -> list[str]:
    problems: list[str] = []
    if rep["layer"] == "vector":
        if rep["wrong_accept"]:
            problems.append(f"存在 {len(rep['wrong_accept'])} 条错误放行（必须为 0）")
        for intent, m in rep["metrics"].items():
            if intent not in SAFE_ROUTE_INTENTS:
                continue
            if (m["tp"] + m["fp"]) and m["precision"] < min_precision:
                problems.append(f"{intent} precision={m['precision']} < {min_precision}")
            if (m["tp"] + m["fn"]) and m["recall"] == 0.0:
                problems.append(f"{intent} recall=0（该意图完全没被路由到）")
        for extra in (extra_reports or []):
            if extra["wrong_accept"]:
                problems.append(
                    f"改写集存在 {len(extra['wrong_accept'])} 条错误放行（必须为 0）")
    else:
        if rep["accuracy"] < min_accuracy:
            problems.append(f"accuracy={rep['accuracy']} < {min_accuracy}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", default="vector", choices=sorted(PREDICTORS))
    ap.add_argument("--min-precision", type=float, default=0.9)
    ap.add_argument("--min-accuracy", type=float, default=0.8)
    ap.add_argument("--report", default="")
    ap.add_argument("--no-paraphrase", action="store_true",
                    help="跳过改写集评测（embedding 层泛化度量）")
    args = ap.parse_args()

    rep = evaluate(args.layer)
    text = render(rep, args.min_precision, args.min_accuracy)
    extra_reports: list[dict] = []
    if args.layer == "vector" and not args.no_paraphrase:
        para = evaluate_paraphrase(args.layer)
        extra_reports.append(para)
        text += "\n\n" + render(para, args.min_precision, args.min_accuracy)
        text += (f"\n\n## 改写集小结\n\n- 命中 {para['correct']}/{para['total']}"
                 f"，错误放行 {len(para['wrong_accept'])}"
                 f"，后端分布 {para.get('backends') or {}}")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"[EVAL] 报告已写入 {args.report}")
    else:
        print(text)

    problems = gate(rep, args.min_precision, args.min_accuracy, extra_reports)
    if problems:
        print("\n[GATE] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\n[GATE] 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
