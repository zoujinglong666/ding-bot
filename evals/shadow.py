# -*- coding: utf-8 -*-
"""Shadow 模式：从真实日志提取问题，只跑意图/规划，不执行工具、不发消息。

用法：
  python evals/shadow.py --dry-run            # 只看会跑哪些问题
  python evals/shadow.py --limit 5            # 真跑 5 条（会调用模型）
  python evals/shadow.py --with-intent --limit 5
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import reply_bot as rb  # noqa: E402

MSG_RE = re.compile(r"^\[MSG\]\s+.*?:\s*(.+)$")
_SKIP_CMDS = {"开启代聊", "关闭代聊", "代聊状态"}


def extract_questions(path: str, limit: int = 5) -> list[str]:
    """从 reply_bot.out.log 的 [MSG] 行提取最近的问题，去重、去命令"""
    questions: list[str] = []
    seen: set[str] = set()
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = MSG_RE.match(line.rstrip("\n"))
            if not m:
                continue
            q = m.group(1).strip()
            q = re.sub(r"^@\S+\s*", "", q).strip()
            if len(q) < 2 or q in seen or q in _SKIP_CMDS:
                continue
            if q.startswith("[图片消息]"):
                continue
            seen.add(q)
            questions.append(q)
    return questions[-limit:] if limit > 0 else questions


async def shadow_one(question: str, with_intent: bool, admin: bool) -> dict:
    rb.TRACE_ID.set("shadow")
    started = time.monotonic()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "question": question,
           "intent": None, "need_tools": None, "goal": "", "steps": [],
           "elapsed_ms": 0, "model_blocked": False, "error": ""}
    try:
        intent = None
        if with_intent:
            intent = await rb.classify_intent_llm(question, "shadow", "shadow")
            rec["intent"] = {k: intent.get(k) for k in
                             ("intent", "confidence", "source", "goal")}
        plan = await rb._make_plan(
            "shadow", "shadow", question, time.monotonic() + 90,
            is_admin_user=admin, allowed_tools=None,
            intent_hint=(intent or {}).get("intent", ""))
        if plan:
            rec["need_tools"] = bool(plan.get("need_tools"))
            rec["goal"] = str(plan.get("goal") or "")
            rec["steps"] = [
                {"tool": s.get("tool"), "args": s.get("args") or {},
                 "purpose": s.get("purpose") or ""}
                for s in (plan.get("steps") or [])
            ]
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
    rec["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    rec["model_blocked"] = rb._model_blocked()
    return rec


async def run(args) -> int:
    if args.no_decision:
        rb.DECISION_ROUTER = False
    questions = extract_questions(args.source, args.limit)
    if not questions:
        print(f"没有从 {args.source} 提取到问题")
        return 1
    print(f"Shadow 问题数：{len(questions)}（只规划，不执行工具、不发消息）")
    if args.dry_run:
        for q in questions:
            print(f"- {q}")
        return 0
    out = open(args.out, "a", encoding="utf-8")
    try:
        for i, q in enumerate(questions, 1):
            print(f"[{i}/{len(questions)}] {q[:60]}")
            rec = await shadow_one(q, args.with_intent, not args.non_admin)
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            print(f"  -> need_tools={rec['need_tools']} "
                  f"tools={[s['tool'] for s in rec['steps']]} "
                  f"{rec['elapsed_ms']}ms {rec['error'] or ''}")
            if rec["model_blocked"]:
                print("模型限流冷却中，停止后续 shadow")
                break
    finally:
        out.close()
    print(f"报告已追加：{args.out}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Shadow 规划器（不执行、不发送）")
    p.add_argument("--source", default=os.path.join(ROOT, "reply_bot.out.log"))
    p.add_argument("--out", default=os.path.join(ROOT, "evals", "shadow_report.jsonl"))
    p.add_argument("--limit", type=int, default=5, help="最多跑最近 N 条，0=全部")
    p.add_argument("--with-intent", action="store_true", help="先跑意图识别再规划")
    p.add_argument("--non-admin", action="store_true", help="按非管理员视角规划")
    p.add_argument("--no-decision", action="store_true",
                   help="跳过工具决策层，减少模型调用（额度紧张时用）")
    p.add_argument("--dry-run", action="store_true", help="只打印问题，不调用模型")
    return asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
