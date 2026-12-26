# -*- coding: utf-8 -*-
"""答案级评测 runner。

用法：
    python -X utf8 evals/run_answer_evals.py selftest
    python -X utf8 evals/run_answer_evals.py score --answers evals/fixtures/answers_20261208.jsonl
    python -X utf8 evals/run_answer_evals.py score --answers out.jsonl --out evals/baseline_report.json
    python -X utf8 evals/run_answer_evals.py task-selftest
    python -X utf8 evals/run_answer_evals.py task-score --records evals/fixtures/task_records_synthetic.jsonl

说明：
- `selftest` 只验证判分器本身（无网络），作为 CI 门禁；
- `score` 对给定答复批量判分并输出五个指标；答案文件每行 {"id": ..., "answer": ...}；
- `task-selftest` / `task-score` 是任务级评测（动作/证据/拆解/计划/工具参数/恢复/延迟/token 全指标门禁），
  记录文件每行一条任务执行记录，报告写入 gate 字段；
- 采集真实答复的入口在 compose 单出口落地后接入（reply_bot 加 EVAL_DRY_RUN=1 直接产出 answers.jsonl），
  现阶段用 fixtures 里的真实事故答复建立基线。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evals.answer_eval import (  # noqa: E402
    evaluate, format_report, load_answers, load_cases, normalize, selftest)
from evals import task_eval  # noqa: E402

DB_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "agent_logs.sqlite")


def _qkey(text: str) -> str:
    """问题归一化键：去空白/全半角差异 + 去掉首尾标点，避免「最多」与「最多！」漏匹配。"""
    return normalize(text).strip("！!。.？?、,，")


def match_captured(cases: list[dict], rows: list[dict]) -> dict[str, dict]:
    """把落库的 turn.answered 行匹配到用例：按问题归一化后等值匹配，取最新一条。

    rows: [{"ts":..., "question":..., "answer":..., "intent":...}]
    """
    index = {}
    for case in cases:
        index.setdefault(_qkey(case.get("q") or ""), case.get("id"))
    picked: dict[str, dict] = {}
    for row in sorted(rows, key=lambda r: str(r.get("ts") or "")):
        cid = index.get(_qkey(row.get("question") or ""))
        if cid:
            picked[cid] = row      # 后写覆盖 = 取最新
    return picked


def load_captured(since: str | None = None) -> list[dict]:
    import sqlite3

    if not os.path.exists(DB_FILE):
        return []
    conn = sqlite3.connect(DB_FILE)
    sql = ("select ts, payload from journal_events where event='turn.answered'"
           + (" and ts >= ?" if since else "") + " order by id")
    rows = []
    for ts, payload in conn.execute(sql, ((since,) if since else ())):
        try:
            data = json.loads(payload or "{}")
        except Exception:
            continue
        rows.append({"ts": ts, "question": data.get("question") or "",
                     "answer": data.get("answer") or "",
                     "intent": data.get("intent") or ""})
    return rows


def _cmd_capture(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    picked = match_captured(cases, load_captured(args.since))
    with open(args.out, "w", encoding="utf-8") as fh:
        for cid, row in picked.items():
            fh.write(json.dumps(
                {"id": cid, "answer": row["answer"], "source": f"journal {row['ts']}",
                 "intent": row.get("intent")}, ensure_ascii=False) + "\n")
    print(f"[CAPTURE] 命中用例 {len(picked)}/{len(cases)} -> {args.out}")
    missing = [c["id"] for c in cases if c["id"] not in picked]
    if missing:
        print(f"[CAPTURE] 未命中（需等真实提问发生）：{missing}")
    return 0


def _cmd_selftest(_: argparse.Namespace) -> int:
    result = selftest()
    print(result)
    return 0 if "ok=True" in result else 1


def _cmd_score(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    answers = load_answers(args.answers)
    report = evaluate(cases, answers)
    title = f"答案级评测 · {os.path.basename(args.answers)}"
    print(format_report(report, title))

    missed = [c["id"] for c in cases if c.get("id") not in answers]
    if missed:
        print(f"未提供答复的用例（{len(missed)}）：{missed}")

    gate = report["forbidden_rate"]
    print(f"\n[GATE] 禁止项违规率={gate:.2%} 目标=0%")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"[OUT] {args.out}")
    # 只对「禁止项违规」硬失败；其它指标先观察，避免一上来就卡死 CI
    return 0 if gate == 0 else 2


def _cmd_task_selftest(_: argparse.Namespace) -> int:
    result = task_eval.selftest()
    print(result)
    return 0 if "ok=True" in result else 1


def _cmd_task_score(args: argparse.Namespace) -> int:
    cases = task_eval.load_cases(args.cases)
    records = task_eval.load_records(args.records)
    report = task_eval.evaluate(cases, records)
    gate = task_eval.gate_report(report)
    report["gate"] = gate
    title = f"任务级评测 · {os.path.basename(args.records)}"
    print(task_eval.format_report(report, title))
    print(f"\n[GATE] ok={gate['ok']} violations={gate['violations']}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"[OUT] {args.out}")
    return 0 if gate["ok"] else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="答案级评测（第 0 步）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_self = sub.add_parser("selftest", help="验证判分器本身")
    p_self.set_defaults(func=_cmd_selftest)

    p_score = sub.add_parser("score", help="对答案文件批量判分")
    p_score.add_argument("--answers", required=True, help="answers.jsonl 路径")
    p_score.add_argument("--cases", default=None, help="用例文件（默认 evals/answer_cases.json）")
    p_score.add_argument("--out", default=None, help="报告输出路径")
    p_score.set_defaults(func=_cmd_score)

    p_cap = sub.add_parser("capture", help="从 journal_events 抽取真实答复")
    p_cap.add_argument("--out", default="evals/captured_answers.jsonl")
    p_cap.add_argument("--since", default=None, help="只取该时间之后的记录，如 2026-12-08")
    p_cap.add_argument("--cases", default=None)
    p_cap.set_defaults(func=_cmd_capture)

    p_ts = sub.add_parser("task-selftest", help="验证任务级判分器本身")
    p_ts.set_defaults(func=_cmd_task_selftest)

    p_tscore = sub.add_parser("task-score", help="对任务执行记录批量判分并过全指标门禁")
    p_tscore.add_argument("--records", required=True, help="任务记录 JSONL 路径")
    p_tscore.add_argument("--cases", default=None, help="任务用例文件（默认 evals/task_cases.json）")
    p_tscore.add_argument("--out", default=None, help="报告输出路径")
    p_tscore.set_defaults(func=_cmd_task_score)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
