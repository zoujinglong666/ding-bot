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

from app.agent_core.semantic_router import (  # noqa: E402
    EXPANDED_ROUTE_INTENTS, SAFE_ROUTE_INTENTS, route,
)
from evals.dataset import (GOLD_CASES, LLM_ABSTAIN_Q,  # noqa: E402
                           PARAPHRASE_ABSTAIN_CASES, PARAPHRASE_CASES,
                           RULE_ABSTAIN_Q)
from evals.person_cases import PERSON_CASES  # noqa: E402

# 各层只评测自己负责的样本：
# - 向量层只路由 6 个只读安全意图，人簇不属于它；
# - 规则层与 LLM 层才是人簇的主责。
LAYER_CASES: dict[str, list[dict]] = {
    "vector": GOLD_CASES,
    "rule": GOLD_CASES + PERSON_CASES,
    "llm": GOLD_CASES + PERSON_CASES,
}


def _predict_vector(q: str) -> tuple[str | None, dict]:
    r = route(q)
    return (r["intent"] if r["accepted"] else None), r


def _predict_rule(q: str) -> tuple[str | None, dict]:
    from app.intent.agent_intent import classify_intent
    d = classify_intent(q)
    return str(d.get("intent") or ""), d


def _predict_llm(q: str) -> tuple[str | None, dict]:
    from app.runtime import reply_bot
    d = asyncio.run(reply_bot.classify_intent_llm(
        q, "评测", "eval-oid", deadline=time.time() + 60))
    return str(d.get("intent") or ""), d


PREDICTORS = {"vector": _predict_vector, "rule": _predict_rule, "llm": _predict_llm}


def _abstain_applies(case: dict, layer: str) -> bool:
    """该样本是否要求这一层弃权。

    向量层沿用 expect_abstain（任何一条都应弃权）；rule/llm 只看各自清单——
    它们对「理解成什么意图」负责，不能套用向量层「不许路由」的口径。
    """
    if not case.get("expect_abstain"):
        return False
    if layer == "vector":
        # 白名单扩展后，原本「人簇必须弃权」的样本变成可安全路由的正例；
        # 只有仍未进入白名单的意图才保留「必须弃权」语义。
        return str(case.get("intent") or "") not in SAFE_ROUTE_INTENTS
    if layer == "rule":
        return case.get("q") in RULE_ABSTAIN_Q
    if layer == "llm":
        return case.get("q") in LLM_ABSTAIN_Q
    return False


def _is_abstained(pred: str | None, raw: dict | None, layer: str) -> bool:
    """非向量层：落到 general/abstain 或要求澄清都算正确弃权。"""
    if layer == "vector":
        return pred is None
    if not pred or str(pred) in ("general", "abstain"):
        return True
    return bool((raw or {}).get("need_clarify"))


def evaluate(layer: str, cases: list[dict] | None = None) -> dict:
    predict = PREDICTORS[layer]
    if cases is None:
        cases = LAYER_CASES.get(layer, GOLD_CASES)
    per: dict[str, dict[str, int]] = {}
    # gold -> pred -> 次数；只统计普通样本（应弃权样本走 wrong_accept 单独度量）
    confusion: dict[str, dict[str, int]] = {}
    details: list[dict] = []
    abstain = 0
    abstain_ok = 0
    wrong_accept: list[dict] = []
    backends: dict[str, int] = {}
    backend_stats: dict[str, dict[str, int]] = {}

    for case in (cases if cases is not None else GOLD_CASES):
        gold = case["intent"]
        # 规则/LLM 层沿用「不适用就跳过」的旧语义；向量层白名单扩展后，
        # 不再要求弃权的样本退回普通标注样本参与 precision 统计。
        expect_abstain = bool(case.get("expect_abstain"))
        if layer != "vector" and expect_abstain and not _abstain_applies(case, layer):
            continue
        expect_abstain = expect_abstain and _abstain_applies(case, layer)
        pred, raw = predict(case["q"])
        abstained = _is_abstained(pred, raw, layer)
        if abstained:
            abstain += 1
        backend = str((raw or {}).get("backend") or "")
        if expect_abstain:
            ok = abstained
            if ok:
                abstain_ok += 1
            else:
                wrong_accept.append({"q": case["q"], "gold": gold, "pred": pred,
                                     "note": case.get("note", "")})
            details.append({"q": case["q"], "gold": f"{gold}（应弃权）",
                            "pred": pred or "（弃权）",
                            "ok": ok, "raw": raw, "expect_abstain": True})
        else:
            stat = per.setdefault(gold, {"tp": 0, "fp": 0, "fn": 0})
            if pred == gold:
                stat["tp"] += 1
            else:
                stat["fn"] += 1
                if pred:
                    per.setdefault(pred, {"tp": 0, "fp": 0, "fn": 0})["fp"] += 1
            pred_label = pred or "（弃权）"
            row = confusion.setdefault(gold, {})
            row[pred_label] = row.get(pred_label, 0) + 1
            ok = pred == gold
            details.append({"q": case["q"], "gold": gold, "pred": pred or "（弃权）",
                            "ok": ok, "raw": raw, "expect_abstain": False})
        if backend:
            backends[backend] = backends.get(backend, 0) + 1
            bs = backend_stats.setdefault(
                backend, {"total": 0, "correct": 0, "abstain": 0})
            bs["total"] += 1
            bs["correct"] += int(ok)
            bs["abstain"] += int(abstained)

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
            "wrong_accept": wrong_accept, "backends": backends,
            "backend_stats": backend_stats, "confusion": confusion}


def paraphrase_recall(rep: dict) -> float:
    """改写集正向样本召回（应弃权样本不计入，否则弃权正确会被误算成命中）。"""
    positive = [d for d in rep.get("details", []) if not d.get("expect_abstain")]
    return (round(sum(1 for d in positive if d["ok"]) / len(positive), 4)
            if positive else 0.0)


def evaluate_paraphrase(layer: str = "vector") -> dict:
    """改写集：度量 embedding 的泛化增量（n-gram 覆盖不到的句子）。"""
    return evaluate(layer, PARAPHRASE_CASES + PARAPHRASE_ABSTAIN_CASES)


def _confusion_labels(confusion: dict[str, dict[str, int]]) -> list[str]:
    labels = set(confusion)
    for row in confusion.values():
        labels.update(row)
    return sorted(labels)


def render_confusion(confusion: dict[str, dict[str, int]]) -> list[str]:
    """渲染混淆矩阵：行=真值，列=预测；另给出「错误去向」排序表。

    全矩阵在类别数 <= 15 时输出，否则只输出错误去向，避免报告横向爆炸。
    """
    if not confusion:
        return []
    labels = _confusion_labels(confusion)
    pairs = [(g, p, n) for g, row in confusion.items()
             for p, n in row.items() if p != g]
    pairs.sort(key=lambda x: (-x[2], x[0], x[1]))
    lines = ["", "## 混淆矩阵（行=真值，列=预测）", ""]
    if len(labels) <= 15:
        lines.append("| 真值 \\ 预测 | " + " | ".join(labels) + " | 合计 |")
        lines.append("|" + "---|" * (len(labels) + 2))
        for gold in sorted(confusion):
            row = confusion[gold]
            cells = " | ".join(str(row.get(label, 0)) for label in labels)
            lines.append(f"| {gold} | {cells} | {sum(row.values())} |")
    else:
        lines.append(f"- 标签数 {len(labels)} 过多，仅输出错误去向（见下）")
    lines += ["", "## 错误去向（真值 → 预测）", ""]
    if pairs:
        lines += ["| 真值 → 预测 | 次数 |", "|---|---|"]
        for gold, pred, n in pairs:
            lines.append(f"| {gold} → {pred} | {n} |")
    else:
        lines.append("- 无")
    return lines


def render(rep: dict, min_precision: float, min_accuracy: float) -> str:
    lines = [f"# 意图评测报告（layer={rep['layer']}）", ""]
    lines.append(f"- 样本数：{rep['total']}")
    lines.append(f"- 命中：{rep['correct']}（accuracy={rep['accuracy']}）")
    if rep["layer"] == "vector":
        lines.append(f"- 弃权：{rep['abstain']}（abstain_rate={rep['abstain_rate']}）")
    else:
        expected = rep["abstain_ok"] + len(rep["wrong_accept"])
        lines.append(f"- 应弃权 {expected} 条：正确弃权 {rep['abstain_ok']}，"
                     f"错误放行 {len(rep['wrong_accept'])}")
    top_pairs = sorted(
        ((g, p, n) for g, row in (rep.get("confusion") or {}).items()
         for p, n in row.items() if p != g),
        key=lambda x: (-x[2], x[0], x[1]))[:3]
    if top_pairs:
        lines.append("- 主要混淆：" + "，".join(f"{g}→{p}({n})" for g, p, n in top_pairs))
    if rep["layer"] == "vector":
        lines.append(f"- 应弃权且正确弃权：{rep['abstain_ok']}")
        lines.append(f"- 错误放行（应弃权却被 accepted）：{len(rep['wrong_accept'])}")
        backends = rep.get("backends") or {}
        if backends:
            lines.append("- 决策后端分布："
                         + "，".join(f"{k}={v}" for k, v in sorted(backends.items())))
        for backend, s in sorted((rep.get("backend_stats") or {}).items()):
            lines.append(f"- 后端 {backend}：{s['correct']}/{s['total']} 正确，"
                         f"弃权 {s['abstain']}")
        positive = [d for d in rep["details"] if not d.get("expect_abstain")]
        if positive:
            lines.append(f"- 正向样本召回：{sum(1 for d in positive if d['ok'])}/"
                         f"{len(positive)}")
    lines += ["", "## 每意图准确率 / 召回率", "",
              "| 意图 | TP | FP | FN | precision | recall | F1 |",
              "|---|---|---|---|---|---|---|"]
    for intent, m in sorted(rep["metrics"].items()):
        lines.append(f"| {intent} | {m['tp']} | {m['fp']} | {m['fn']} | "
                     f"{m['precision']} | {m['recall']} | {m['f1']} |")
    lines += render_confusion(rep.get("confusion") or {})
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
         extra_reports: list[dict] | None = None,
         min_rule_precision: float = 0.95,
         min_paraphrase_recall: float = 0.6) -> list[str]:
    problems: list[str] = []
    if rep["layer"] == "vector":
        if rep["wrong_accept"]:
            problems.append(f"存在 {len(rep['wrong_accept'])} 条错误放行（必须为 0）")
        for intent, m in rep["metrics"].items():
            if intent not in SAFE_ROUTE_INTENTS:
                continue
            if (m["tp"] + m["fp"]) and m["precision"] < min_precision:
                problems.append(f"{intent} precision={m['precision']} < {min_precision}")
            # 扩展人簇意图在 64 条黄金集里每类只有 1 条样本，recall=0 没有
            # 统计意义；它们的 precision 由 check_vector_expansion.py 在
            # 100 条人簇集上单独验证。基准 6 个意图仍保留召回门槛。
            if (m["tp"] + m["fn"]) and m["recall"] == 0.0 \
                    and intent not in EXPANDED_ROUTE_INTENTS:
                problems.append(f"{intent} recall=0（该意图完全没被路由到）")
        for extra in (extra_reports or []):
            if extra["wrong_accept"]:
                problems.append(
                    f"改写集存在 {len(extra['wrong_accept'])} 条错误放行（必须为 0）")
            recall = paraphrase_recall(extra)
            # 只有 embedding 真的生效时才卡改写集召回：n-gram 降级模式下
            # 改写集大量弃权是预期行为（会回落到 LLM），不该把 CI 卡死。
            backends = set(extra.get("backends") or {}) | set(rep.get("backends") or {})
            if backends & {"local", "api"} and recall < min_paraphrase_recall:
                problems.append(
                    f"改写集召回={recall} < {min_paraphrase_recall}（embedding 后端）")
    else:
        # 规则/LLM 层同样禁止「该弃权却给出高置信意图」：这类错误会被直接拿去做工具调用
        if rep["wrong_accept"]:
            problems.append(
                f"存在 {len(rep['wrong_accept'])} 条错误放行（该弃权却给出确定意图，必须为 0）")
        if rep["layer"] == "rule":
            # 规则层的 general 是「没认出来」的弃权桶，不是可执行意图。
            # 用总 accuracy 卡它等于惩罚「老实承认没听懂」，所以只看真正
            # 被规则判出过的意图的 precision（它们才是下游会直接执行的）。
            covered = {i: m for i, m in rep["metrics"].items()
                       if i != "general" and (m["tp"] + m["fp"]) > 0}
            if not covered:
                problems.append("规则层没有覆盖任何意图，无法验证 precision")
            for intent, m in sorted(covered.items()):
                if m["precision"] < min_rule_precision:
                    problems.append(
                        f"规则层 {intent} precision={m['precision']} < {min_rule_precision}")
        elif rep["accuracy"] < min_accuracy:
            problems.append(f"accuracy={rep['accuracy']} < {min_accuracy}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", default="vector", choices=sorted(PREDICTORS))
    ap.add_argument("--min-precision", type=float, default=0.9)
    ap.add_argument("--min-accuracy", type=float, default=0.8)
    ap.add_argument("--min-rule-precision", type=float, default=0.95,
                    help="规则层已覆盖意图的最低 precision（不再用总 accuracy）")
    ap.add_argument("--min-paraphrase-recall", type=float, default=0.6,
                    help="embedding 生效时改写集的最低召回")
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
                 f"，正向召回 {paraphrase_recall(para)}"
                 f"，错误放行 {len(para['wrong_accept'])}"
                 f"，后端分布 {para.get('backends') or {}}")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"[EVAL] 报告已写入 {args.report}")
    else:
        print(text)

    problems = gate(rep, args.min_precision, args.min_accuracy, extra_reports,
                    min_rule_precision=args.min_rule_precision,
                    min_paraphrase_recall=args.min_paraphrase_recall)
    if problems:
        print("\n[GATE] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\n[GATE] 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
