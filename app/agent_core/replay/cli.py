# -*- coding: utf-8 -*-
"""回放器命令行：`python -X utf8 -m app.agent_core.replay <子命令>`。

- `replay` 重放录音并打印「现在的代码会发出什么」；
- `diff`   比较两份回放结果（基线 vs 改动后），有阻断项则退出码非 0；
- `audit`  直接审计线上 journal（不录音也能跑），找「确认了却没有动作」这类违规。

回放默认把状态目录指到临时目录：绝不读写生产库、绝不真的发消息。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from app.agent_core.replay.cassette import Cassette
from app.agent_core.replay.diff import diff_outcomes, has_blocking
from app.agent_core.replay.findings import BLOCKING, WARN, Finding


def _isolate_state(explicit: str = "") -> str:
    """回放必须与生产状态隔离：在导入 reply_bot 之前设定状态目录。"""
    target = explicit or tempfile.mkdtemp(prefix="agent-replay-state-")
    os.environ["AGENT_STATE_DIR"] = target
    return target


def _print_findings(findings: list[Finding]) -> None:
    if not findings:
        print("  （无问题）")
        return
    for finding in findings:
        print(f"  {finding}")


def _replay_findings(outcomes) -> list[Finding]:
    findings: list[Finding] = []
    for outcome in outcomes:
        if outcome.error:
            findings.append(Finding("replay_error", BLOCKING,
                                    f"回合 {outcome.turn_seq} 异常: {outcome.error}"))
        for item in outcome.unmatched:
            findings.append(Finding(
                "unrecorded_interaction", BLOCKING,
                f"回合 {outcome.turn_seq} 出现录音里没有的调用: {item}"))
        for item in outcome.drift:
            findings.append(Finding(
                "request_drift", WARN,
                f"回合 {outcome.turn_seq} 请求与录音不一致: {item}"))
        if outcome.recorded_sends:
            recorded = [(s["chat_id"], s["text"]) for s in outcome.recorded_sends]
            actual = [(s["chat_id"], s["text"]) for s in outcome.sends]
            if recorded != actual:
                findings.append(Finding(
                    "replay_mismatch", WARN,
                    f"回合 {outcome.turn_seq} 回放产出与录音当时不一致"))
    return findings


def cmd_replay(args) -> int:
    cassette = Cassette.load(args.cassette)
    if not cassette.turns():
        print(f"[REPLAY] 录音里没有 turn: {args.cassette}")
        return 1
    state_dir = _isolate_state(args.state_dir)
    print(f"[REPLAY] 状态目录: {state_dir}")
    from app.agent_core.replay.runner import replay_all  # 延迟导入：先隔离状态目录

    outcomes = asyncio_run(replay_all(cassette, strict=args.strict,
                                      timeout=args.timeout))
    for outcome in outcomes:
        print(f"\n[回合 {outcome.turn_seq}] {outcome.question[:60]!r} "
              f"({outcome.duration_ms}ms)")
        for index, send in enumerate(outcome.sends, 1):
            print(f"  发送#{index} -> {send['chat_id'][-8:]}: {send['text'][:120]}")
        print(f"  模型调用 {len(outcome.model_calls)} 次，工具 {len(outcome.tool_calls)} 次")
    findings = _replay_findings(outcomes)
    print("\n[结论]")
    _print_findings(findings)
    if args.out:
        Path(args.out).write_text(json.dumps(
            [o.as_dict() for o in outcomes], ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"[REPLAY] 结果已写入 {args.out}")
    return 1 if has_blocking(findings) else 0


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


def _load_outcomes(path: str):
    from app.agent_core.replay.runner import Outcome

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    outcomes = []
    for item in items:
        outcome = Outcome()
        for key, value in (item or {}).items():
            if hasattr(outcome, key):
                setattr(outcome, key, value)
        outcomes.append(outcome)
    return outcomes


def cmd_diff(args) -> int:
    baseline = _load_outcomes(args.baseline)
    candidate = _load_outcomes(args.candidate)
    if len(baseline) != len(candidate):
        print(f"[DIFF] 回合数不同: {len(baseline)} vs {len(candidate)}")
        return 1
    findings: list[Finding] = []
    for left, right in zip(baseline, candidate, strict=True):
        for finding in diff_outcomes(left, right):
            findings.append(Finding(finding.code, finding.severity,
                                    f"回合 {left.turn_seq}: {finding.detail}",
                                    finding.extra))
    print(f"[DIFF] 基线 {args.baseline} vs 现状 {args.candidate}")
    _print_findings(findings)
    return 1 if has_blocking(findings) else 0


def cmd_audit(args) -> int:
    # 先解析要审计的库（默认是生产库），*再*隔离状态目录，最后导入 audit。
    # 顺序反了就会去临时目录找日志，或把 pending_action 钉在生产库上。
    from app.agent_core.state_paths import state_path

    db = Path(args.db) if args.db else state_path("agent_logs.sqlite", "AGENT_LOG_DB")
    _isolate_state(args.state_dir)
    from app.agent_core.replay.audit import audit_db

    traces = [t.strip() for t in (args.traces or "").split(",") if t.strip()]
    result = audit_db(db, since=args.since, limit=args.limit, traces=traces or None)
    total = sum(len(v) for v in result.values())
    print(f"[AUDIT] {db} since={args.since or '-'} traces={len(result)} "
          f"findings={total}")
    if args.json:
        print(json.dumps({k: [f.as_dict() for f in v] for k, v in result.items()},
                         ensure_ascii=False, indent=2))
    else:
        for trace_id, findings in result.items():
            print(f"\n[trace={trace_id}]")
            for finding in findings:
                print(f"  {finding}")
    return 1 if any(f.blocking for v in result.values() for f in v) else 0


def cmd_record(_args) -> int:
    print("录音在机器人进程内启用：在 .env 或命令行设置\n"
          "  REPLAY_RECORD=evals/replay/<名字>.jsonl\n"
          "然后重启 `python -m app.runtime.reply_bot`；每个回合的模型/工具/发送/路由会即时追加到该文件。\n"
          "停止录音：去掉该环境变量并重启。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.agent_core.replay",
                                     description="回合回放与历史审计")
    sub = parser.add_subparsers(dest="command", required=True)

    p_replay = sub.add_parser("replay", help="重放录音")
    p_replay.add_argument("--cassette", required=True)
    p_replay.add_argument("--out", default="", help="把回放结果写成 JSON（供 diff 用）")
    p_replay.add_argument("--strict", action="store_true",
                          help="请求指纹不一致时记为 drift")
    p_replay.add_argument("--timeout", type=float, default=120.0)
    p_replay.add_argument("--state-dir", default="", help="回放用的临时状态目录")
    p_replay.set_defaults(func=cmd_replay)

    p_diff = sub.add_parser("diff", help="比较两份回放结果")
    p_diff.add_argument("--baseline", required=True)
    p_diff.add_argument("--candidate", required=True)
    p_diff.set_defaults(func=cmd_diff)

    p_audit = sub.add_parser("audit", help="审计 journal 里的历史回合")
    p_audit.add_argument("--db", default="", help="agent_logs.sqlite 路径")
    p_audit.add_argument("--since", default="", help="起始时间（ISO）")
    p_audit.add_argument("--traces", default="", help="只看这些 trace（逗号分隔）")
    p_audit.add_argument("--limit", type=int, default=5000)
    p_audit.add_argument("--json", action="store_true")
    p_audit.add_argument("--state-dir", default="",
                         help="审计时与生产状态隔离的目录（默认临时目录）")
    p_audit.set_defaults(func=cmd_audit)

    p_record = sub.add_parser("record", help="如何开启录音")
    p_record.set_defaults(func=cmd_record)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
