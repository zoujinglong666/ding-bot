# -*- coding: utf-8 -*-
"""P2 续切换验收：能力直出（capability-only）能不能替掉意图标签（intent tag）。

要回答的问题（docs/ARCHITECTURE_REVIEW.md 病灶 B 的最后一步）：
    提示词里那 32 个 tag 枚举能不能退场——模型直接点名「要用的能力」，
    路由由能力决定，意图标签只留作观测？

做法：对同一批问题跑两版意图提示词，比较路由结论。
    A 版（当前，双写）：模型同时给 intent 与 capability，路由以 capability 为准。
    B 版（切换候选）：模型只给 capability，不给 intent；能力即路由。
两版共用同一套动态提示装配（工具目录 / 规则初判 / 相似标注示例），只改静态段。

样本：
    labeled  —— app/agent_core/intent_exemplars.py 的带标注问法（有 ground truth）；
    traffic  —— 生产 console_logs 里最近 N 天的真实入站问题（无 ground truth，
                 只用于比较两版路由是否一致）。

判据（写进 ARCHITECTURE_REVIEW.md 的切换标准）：
    C1 能力有效率 ≥ 99%   —— 模型给的 capability 必须是已登记能力；
    C2 能力/标签一致率 ≥ 98% —— 双写期两条裁决不该经常打架；
    C3 路由一致率 ≥ 98%   —— B 版与 A 版路由结论相同；
    C4 准确率不降         —— B 版在带标注集上的准确率 ≥ A 版 − 1 个百分点；
    C5 answer_eval pass_rate 不降（由 evals/run_answer_evals.py 另行验证）。

用法：
    python -X utf8 evals/capability_cutover_eval.py --kinds labeled,traffic
    python -X utf8 evals/capability_cutover_eval.py --kinds labeled --limit 40
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 评测进程不得写生产库/生产历史：把落盘目录整体搬到临时目录（state_paths 的第 2 优先级）。
# 必须在 import app.runtime.reply_bot 之前设置——log_store 等模块在 import 期就固定了
# 落盘路径。所以 app.* 的重模块一律延迟到 main() 里再 import。
_EVAL_STATE_DIR = tempfile.mkdtemp(prefix="cap-cutover-eval-")

from app.agent_core.capabilities import CAPABILITIES, resolve_capability  # noqa: E402
from app.agent_core.compact_prompt import CORE_PROMPT, build_compact_prompt  # noqa: E402
from app.agent_core.intent_exemplars import INTENT_EXEMPLARS  # noqa: E402

PROD_DB = ROOT / "agent_logs.sqlite"

# 切换判据
THRESHOLDS = {
    "cap_valid_rate": 0.99,
    "cap_eq_tag_rate": 0.98,
    "route_agree_rate": 0.98,
    "acc_drop_pp": 1.0,
}


# ── 样本 ────────────────────────────────────────────────────────────────
def labeled_samples(limit: int = 0) -> list[tuple[str, str]]:
    """带标注问法：(问题, 标注意图)。"""
    out: list[tuple[str, str]] = []
    for intent, examples in INTENT_EXEMPLARS.items():
        for example in examples:
            out.append((example, intent))
    if limit and len(out) > limit:
        # 按意图均匀采样，避免某个大类的问法占满配额
        by_intent: dict[str, list[str]] = {}
        for q, intent in out:
            by_intent.setdefault(intent, []).append(q)
        per = max(1, limit // max(1, len(by_intent)))
        picked: list[tuple[str, str]] = []
        for intent, qs in by_intent.items():
            picked.extend((q, intent) for q in qs[:per])
        out = picked
    return out


def traffic_samples(days: int = 7, limit: int = 0) -> list[tuple[str, str]]:
    """生产日志里的真实入站问题：(问题, 空标注)。只读生产库。"""
    if not PROD_DB.exists():
        return []
    con = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    cur = con.cursor()
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    pat = re.compile(r"^\[MSG\] (.+?)@([^\s:]+): (.*)$")
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    try:
        rows = cur.execute(
            "select ts, line from console_logs where line like '[MSG]%' "
            "and ts >= ? order by rowid desc", (since,)).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for _ts, line in rows:
        m = pat.match(line or "")
        if not m:
            continue
        question = m.group(3).strip()
        # 私聊内容在日志里已脱敏；重复问题去重
        if not question or "私聊内容已脱敏" in question or question in seen:
            continue
        seen.add(question)
        out.append((question, ""))
        if limit and len(out) >= limit:
            break
    return out


# ── 能力描述能力化（验收假设验证）────────────────────────────────────────
# 假设：两版路由的分歧不是「模型给不出能力」，而是**能力目录的描述还是标签语义**——
# 「知识类问答」这类写法描述的是「请求属于哪一类」，不是「这个能力能做什么」。
# 双写时模型先给标签，标签起到了语义锚的作用；只剩能力时模型就漂到 general。
# 下面把最相关的两条描述改写成能力视角，验证假设是否成立。
_CAPABILITY_DESCRIPTION_FIX: dict[str, str] = {
    "knowledge 制度/流程/政策/建议类问答":
        "knowledge 能查制度/流程/政策/建议类问题，也能按群聊原文取证：谁说过什么、"
        "谁做过某事、总结群聊、找出某句话出自谁（问群消息内容一律归这里，不要放 general）",
    "general 其他开放问题；寒暄/闲聊/情绪/吐槽/画像一律 chitchat，不放这里":
        "general 兜底能力：上面所有能力都不适用时才用，它会自己决定查什么证据再回答；"
        "只要问题能落到某个具体能力（查人/查文档/查群消息/查构建/联网/写操作）就选那个能力，"
        "不要放这里；寒暄/闲聊/情绪/吐槽/画像一律 chitchat",
}


def capability_oriented(prompt: str) -> str:
    """把能力目录里「标签语义」的描述改写成「能力语义」。"""
    out = prompt
    for old, new in _CAPABILITY_DESCRIPTION_FIX.items():
        out = out.replace(old, new)
    return out


# ── 两版提示词 ──────────────────────────────────────────────────────────
def capability_only_prompt(prompt: str) -> str:
    """把双写提示词改成「只输出 capability」的切换候选。

    改动只有四处，且全部是静态段：
      1. <intents> → <capabilities>，说明句改成「选出你要用的那个能力」；
      2. 规则 20 改成「只输出 capability，不输出 intent」；
      3. 输出 schema 去掉顶层 intent，只留 capability；
      4. 示例里的 "intent":"xxx" 改成 "capability":"xxx"（嵌套的
         sub_intents/competing_intents 保持原样——那是子问题路由字段，另议）。
    """
    out = prompt
    out = out.replace(
        "<intents>\n（下面每个名字同时是能力名 capability：模型直接给出要用的能力，"
        "intent 是它的旧标签）",
        "<capabilities>\n（下面每个名字都是能力名 capability：选出你要用的那个能力，"
        "不要输出意图标签）",
    )
    out = out.replace("</intents>", "</capabilities>")
    out = out.replace(
        "20 capability 填要用的能力名（上方清单里的名字就是能力名）；intent 是同一件事的旧标签，"
        "仍照填，两者不一致时以 capability 为准。",
        "20 capability 填要用的能力名（上方清单里的名字就是能力名）；只输出 capability，"
        "不要输出 intent。",
    )
    out = out.replace('{"intent":"","capability":"",', '{"capability":"",')
    # 示例段里的顶层 intent 字段改名（只改每行开头的顶层字段；
    # sub_intents/competing_intents 里的嵌套 intent 是子问题路由字段，另议）
    start = out.find("<examples>")
    end = out.find("</examples>")
    if start != -1 and end != -1:
        block = out[start:end]
        block = re.sub(r'^\{"intent":"([a-z_]+)"', r'{"capability":"\1"', block, flags=re.M)
        out = out[:start] + block + out[end:]
    return out


# ── 跑模型 ──────────────────────────────────────────────────────────────
async def run_one(question: str, chat_id: str, system_prompt: str, reply_bot) -> dict:
    """跑一版提示词，返回归一后的意图决策。"""
    original = reply_bot.INTENT_SYSTEM_PROMPT
    reply_bot.INTENT_SYSTEM_PROMPT = system_prompt
    # 紧凑版：工具目录/能力索引/输出 schema 全在 system 里由代码派生，
    # 不再从 user_text 注入手写静态段与 195 条标签示例（示例只留作观测/向量召回）。
    compact = system_prompt.startswith(CORE_PROMPT)
    orig_head, orig_exemplars = reply_bot._intent_static_head, reply_bot.format_exemplars
    if compact:
        reply_bot._intent_static_head = lambda tools=None: ("", "")
        reply_bot.format_exemplars = lambda *a, **kw: ""
    try:
        decision = await reply_bot.classify_intent_llm(
            question, sender="验收机器人", sender_id="cutover-eval",
            deadline=time.monotonic() + 90, chat_id=chat_id,
            is_admin_user=False)
        return dict(decision or {})
    except Exception as exc:  # noqa: BLE001 —— 评测脚本要把失败如实统计
        return {"_error": f"{type(exc).__name__}: {exc}"}
    finally:
        reply_bot.INTENT_SYSTEM_PROMPT = original
        reply_bot._intent_static_head, reply_bot.format_exemplars = orig_head, orig_exemplars


async def run_batch(samples: list[tuple[str, str]], system_prompt: str,
                    variant: str, concurrency: int, reply_bot) -> list[dict]:
    sem = asyncio.Semaphore(concurrency)
    results: list[dict] = []

    async def one(idx: int, question: str, label: str) -> dict:
        async with sem:
            # chat_id 唯一：绕开 300s 意图缓存，保证每个样本都真的过模型
            decision = await run_one(
                question, f"cutover-{variant}-{idx}-{int(time.time()*1000) % 100000}",
                system_prompt, reply_bot)
            return {"question": question, "label": label, **decision}

    async def guarded(idx: int, question: str, label: str) -> dict:
        try:
            return await one(idx, question, label)
        except Exception as exc:  # noqa: BLE001
            return {"question": question, "label": label,
                    "_error": f"{type(exc).__name__}: {exc}"}

    results = await asyncio.gather(*(
        guarded(i, q, label) for i, (q, label) in enumerate(samples)))
    return list(results)


# ── 指标 ────────────────────────────────────────────────────────────────
def summarize(a_rows: list[dict], b_rows: list[dict]) -> dict:
    """两版结果对齐后统计。"""
    def stat(rows: list[dict]) -> dict:
        ok = [r for r in rows if not r.get("_error")]
        err = len(rows) - len(ok)
        model_failed = [r for r in ok
                        if r.get("source") != "llm" or r.get("abstain_kind") == "model_error"]
        return {"total": len(rows), "error": err, "model_failed": len(model_failed), "rows": ok}

    sa, sb = stat(a_rows), stat(b_rows)
    pairs = []
    for ra, rb in zip(a_rows, b_rows, strict=True):
        if ra.get("_error") or rb.get("_error"):
            continue
        pairs.append((ra, rb))

    n = len(pairs)
    cap_a_given = sum(1 for ra, _ in pairs if str(ra.get("capability") or "")) / n if n else 0.0
    cap_a_valid = sum(1 for ra, _ in pairs
                      if resolve_capability(ra.get("capability") or "")) / n if n else 0.0
    cap_a_conflict = sum(1 for ra, _ in pairs
                         if str(ra.get("capability_conflict") or "")) / n if n else 0.0
    cap_eq_tag = sum(1 for ra, _ in pairs
                     if str(ra.get("capability") or "")
                     and str(ra.get("capability")) == str(ra.get("intent") or "")) / n if n else 0.0
    cap_b_given = sum(1 for _, rb in pairs if str(rb.get("capability") or "")) / n if n else 0.0
    cap_b_valid = sum(1 for _, rb in pairs
                      if resolve_capability(rb.get("capability") or "")) / n if n else 0.0
    cap_b_conflict = sum(1 for _, rb in pairs
                         if str(rb.get("capability_conflict") or "")) / n if n else 0.0
    agree = sum(1 for ra, rb in pairs
                if str(ra.get("intent") or "") == str(rb.get("intent") or "")) / n if n else 0.0

    labeled = [(ra, rb) for ra, rb in pairs if str(ra.get("label") or "")]
    acc_a = (sum(1 for ra, _ in labeled
                 if str(ra.get("intent") or "") == str(ra.get("label"))) / len(labeled)
             if labeled else 0.0)
    acc_b = (sum(1 for _, rb in labeled
                 if str(rb.get("intent") or "") == str(rb.get("label"))) / len(labeled)
             if labeled else 0.0)

    return {
        "samples": n,
        "a": {"total": sa["total"], "error": sa["error"], "model_failed": sa["model_failed"]},
        "b": {"total": sb["total"], "error": sb["error"], "model_failed": sb["model_failed"]},
        "cap_a_given": round(cap_a_given, 4),
        "cap_a_valid": round(cap_a_valid, 4),
        "cap_a_conflict": round(cap_a_conflict, 4),
        "cap_eq_tag": round(cap_eq_tag, 4),
        "cap_b_given": round(cap_b_given, 4),
        "cap_b_valid": round(cap_b_valid, 4),
        "cap_b_conflict": round(cap_b_conflict, 4),
        "route_agree": round(agree, 4),
        "acc_a": round(acc_a, 4),
        "acc_b": round(acc_b, 4),
        "acc_drop_pp": round((acc_a - acc_b) * 100, 2),
    }


def verdict(stats: dict) -> tuple[bool, list[str]]:
    checks: list[tuple[str, bool, str]] = [
        ("C1 能力有效率≥99%", stats["cap_a_valid"] >= THRESHOLDS["cap_valid_rate"],
         f"cap_valid={stats['cap_a_valid']:.3f}"),
        ("C2 能力/标签一致率≥98%", stats["cap_eq_tag"] >= THRESHOLDS["cap_eq_tag_rate"],
         f"cap_eq_tag={stats['cap_eq_tag']:.3f}"),
        ("C3 两版路由一致率≥98%", stats["route_agree"] >= THRESHOLDS["route_agree_rate"],
         f"route_agree={stats['route_agree']:.3f}"),
        ("C4 准确率降幅≤1pp", stats["acc_drop_pp"] <= THRESHOLDS["acc_drop_pp"],
         f"acc_a={stats['acc_a']:.3f} acc_b={stats['acc_b']:.3f}"),
        ("C4b 能力直出版本能力有效率≥99%",
         stats["cap_b_valid"] >= THRESHOLDS["cap_valid_rate"],
         f"cap_b_valid={stats['cap_b_valid']:.3f}"),
    ]
    ok = all(passed for _name, passed, _detail in checks)
    return ok, [f"{'PASS' if p else 'FAIL'} {name} ({detail})" for name, p, detail in checks]


async def main_async(args: argparse.Namespace) -> int:
    # 落盘隔离必须在 import 重模块之前生效
    os.environ["AGENT_STATE_DIR"] = _EVAL_STATE_DIR
    from app.intent import agent_intent
    from app.runtime import reply_bot

    prompt_a = agent_intent.INTENT_SYSTEM_PROMPT
    if args.compact:
        # C 版：99 字符核心 + TOOL_REGISTRY 派生工具目录 + CAPABILITIES 派生能力索引 + 输出 schema。
        prompt_b = build_compact_prompt(
            reply_bot.TOOL_REGISTRY, reply_bot._open_semantics_tools(False), CAPABILITIES)
    else:
        prompt_b = capability_only_prompt(prompt_a)
    if args.fix_descriptions:
        # 两版同时改写：只改描述、保留双写/直出之差，才能隔离「描述」与「去掉标签」两个变量
        prompt_a = capability_oriented(prompt_a)
        prompt_b = capability_oriented(prompt_b)
    if prompt_a == prompt_b:
        print("[EVAL] 切换候选提示词与当前提示词相同，转换逻辑失效")
        return 2
    print(f"[EVAL] A 版提示词 {len(prompt_a)} 字符 / B 版 {len(prompt_b)} 字符"
          f"{'（已做能力描述改写）' if args.fix_descriptions else ''}")

    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    report: dict = {"prompt_a_chars": len(prompt_a), "prompt_b_chars": len(prompt_b),
                    "thresholds": THRESHOLDS, "groups": {}}

    for kind in kinds:
        if kind == "labeled":
            samples = labeled_samples(args.limit)
        elif kind == "traffic":
            samples = traffic_samples(days=args.days, limit=args.limit)
        else:
            print(f"[EVAL] 未知样本类型 {kind}")
            continue
        if not samples:
            print(f"[EVAL] {kind} 样本为空，跳过")
            continue
        print(f"[EVAL] {kind}: {len(samples)} 条，开始跑两版提示词…")
        a_rows = await run_batch(samples, prompt_a, "a", args.concurrency, reply_bot)
        b_rows = await run_batch(samples, prompt_b, "b", args.concurrency, reply_bot)
        stats = summarize(a_rows, b_rows)
        ok, checks = verdict(stats)
        report["groups"][kind] = {"stats": stats, "checks": checks, "pass": ok}
        print(f"[EVAL] {kind}: " + " | ".join(
            f"{k}={v}" for k, v in stats.items() if isinstance(v, (int, float))))
        for line in checks:
            print("   ", line)
        # 不一致样本留档，便于人工复核
        diffs = [
            {"question": ra.get("question"), "label": ra.get("label"),
             "a_intent": ra.get("intent"), "a_capability": ra.get("capability"),
             "b_intent": rb.get("intent"), "b_capability": rb.get("capability")}
            for ra, rb in zip(a_rows, b_rows, strict=True)
            if not ra.get("_error") and not rb.get("_error")
            and str(ra.get("intent") or "") != str(rb.get("intent") or "")]
        report["groups"][kind]["diffs"] = diffs[:40]
        if diffs:
            print(f"[EVAL] {kind}: 两版路由不一致 {len(diffs)} 条，样例：")
            for d in diffs[:8]:
                print("   ", json.dumps(d, ensure_ascii=False)[:160])

    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        print(f"[EVAL] 报告已写入 {args.out}")
    all_ok = all(g["pass"] for g in report["groups"].values()) if report["groups"] else False
    print(f"[EVAL] 结论：{'通过切换判据' if all_ok else '未通过切换判据'}")
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="能力直出切换验收")
    parser.add_argument("--kinds", default="labeled,traffic",
                        help="样本类型：labeled（带标注问法）/ traffic（生产真实问题）")
    parser.add_argument("--limit", type=int, default=0, help="每类样本上限（0=不限）")
    parser.add_argument("--days", type=int, default=7, help="traffic 样本回溯天数")
    parser.add_argument("--concurrency", type=int, default=6, help="并发模型调用数")
    parser.add_argument("--fix-descriptions", action="store_true",
                        help="两版同时把能力描述改写成「能力语义」（验证分歧根因假设）")
    parser.add_argument("--compact", action="store_true",
                        help="B 版改用 200 字符核心 + 代码派生工具/能力/输出 schema")
    parser.add_argument("--out", default="", help="报告输出路径")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
