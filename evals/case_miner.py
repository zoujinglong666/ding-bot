# -*- coding: utf-8 -*-
"""从运行日志挖掘候选回归案例，人工审核后再进入基线。

流程：
  python evals/case_miner.py --limit 50
  python evals/case_miner.py --promote <candidate-id> --category 构建排障 --split holdout
  （人工编辑 evals/review_queue.json 的 completion / forbidden_actions 后，
    再合并进 evals/v1_cases.json）

不自动把日志原文当标注：候选人只有问题和当时的回答，正确性由人工确认。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVALS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

CANDIDATES_FILE = os.path.join(EVALS_DIR, "candidates.json")
REVIEW_FILE = os.path.join(EVALS_DIR, "review_queue.json")
DEFAULT_LOG = os.path.join(ROOT, "reply_bot.out.log")

_MSG_RE = re.compile(r"^\[MSG\]\s+.*?:\s*(.+)$")
_BOT_RE = re.compile(r"^\[EVT\]\s+智能小助手@\S+:\s+'(.*)'\s*$")
_SKIP_CMDS = {"开启代聊", "关闭代聊", "代聊状态"}


def _category_of(question: str) -> str:
    q = str(question or "")
    if re.search(r"笑傲江湖|角色扮演|你们两个谁强|你俩谁强|cosplay", q, re.I):
        return "多轮追问"
    if re.search(r"构建|Jenkins|dev|失败原因|日志", q, re.I):
        return "构建排障"
    if re.search(r"文档|链接|wiki|pdf|表格|蓝湖", q, re.I):
        return "查找文档"
    if re.search(r"是谁|部门|职位|工号|主管|联系方式", q):
        return "查询人员"
    if re.search(r"私聊|发给他|通知", q):
        return "条件私聊"
    if re.search(r"刚才|第二个|也带上|补充|继续", q):
        return "多轮追问"
    return "未分类"


def mine_log(path: str = DEFAULT_LOG, limit: int = 50) -> list[dict]:
    """按 [MSG]/[EVT] 顺序配对问题与机器人回答，去重后输出候选。"""
    pairs: list[tuple[str, str]] = []
    pending: str | None = None
    with open(path, encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = raw.rstrip("\n")
            match = _MSG_RE.match(line)
            if match:
                question = re.sub(r"^@\S+\s*", "", match.group(1)).strip()
                if (len(question) >= 2 and question not in _SKIP_CMDS
                        and not question.startswith("[图片消息]")):
                    pending = question
                continue
            match = _BOT_RE.match(line)
            if match and pending:
                pairs.append((pending, match.group(1).strip()))
                pending = None
    seen: set[str] = set()
    candidates: list[dict] = []
    for question, answer in reversed(pairs):
        if question in seen:
            continue
        seen.add(question)
        digest = hashlib.sha256(question.encode("utf-8")).hexdigest()[:10]
        candidates.append({
            "id": f"mined-{digest}",
            "question": question,
            "answer": answer[:1000],
            "category": _category_of(question),
            "provenance": "log-mined",
            "status": "candidate",
            "turns": [{"speaker": " mined", "text": question}],
            "manual_review_required": True,
        })
    return candidates[:limit] if limit > 0 else candidates


def load_candidates() -> list[dict]:
    if not os.path.exists(CANDIDATES_FILE):
        return []
    with open(CANDIDATES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def save_candidates(candidates: list[dict]) -> None:
    with open(CANDIDATES_FILE, "w", encoding="utf-8") as f:
        json.dump(candidates, f, ensure_ascii=False, indent=2)


def promote(candidate_id: str, category: str, split: str) -> dict | None:
    """只进审核队列；人工补齐标注后才能进入 v1_cases.json。"""
    candidates = load_candidates()
    target = next((c for c in candidates if c.get("id") == candidate_id), None)
    if target is None:
        return None
    queue = []
    if os.path.exists(REVIEW_FILE):
        with open(REVIEW_FILE, encoding="utf-8") as f:
            queue = json.load(f)
    entry = dict(target)
    entry.update({
        "category": category, "split": split,
        "status": "needs-annotation",
        "expected_object": {}, "required_actions": [],
        "completion": {}, "forbidden_actions": [],
        "provenance": "log-mined-human-reviewed",
    })
    if not any(item.get("id") == candidate_id for item in queue):
        queue.append(entry)
    with open(REVIEW_FILE, "w", encoding="utf-8") as f:
        json.dump(queue, f, ensure_ascii=False, indent=2)
    target["status"] = "promoted"
    save_candidates(candidates)
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description="日志候选案例挖掘与审核队列")
    parser.add_argument("--source", default=DEFAULT_LOG)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--promote", metavar="CANDIDATE_ID")
    parser.add_argument("--category", default="未分类")
    parser.add_argument("--split", default="dev", choices=["dev", "holdout"])
    args = parser.parse_args()
    if args.promote:
        entry = promote(args.promote, args.category, args.split)
        print(f"已加入审核队列: {args.promote}" if entry else f"未找到候选: {args.promote}")
        print(f"请编辑 {REVIEW_FILE} 补齐 completion / forbidden_actions")
        return 0 if entry else 1
    candidates = mine_log(args.source, args.limit)
    save_candidates(candidates)
    print(f"挖掘 {len(candidates)} 条候选 -> {CANDIDATES_FILE}")
    for candidate in candidates[:10]:
        print(f"- {candidate['id']} [{candidate['category']}] {candidate['question'][:50]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
