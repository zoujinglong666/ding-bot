# -*- coding: utf-8 -*-
"""把人工复核过的挖掘候选转成可用标注（mine → 复核 → promote）。

流程：
1. `python -X utf8 evals/miner.py` 从 agent_logs.sqlite 挖候选到 mined_candidates.json；
2. 人工复核：把确认正确的条目 `promoted` 置 true，并按需修正 intent；
3. `python -X utf8 evals/promote_labels.py` 输出 promoted_cases.json，
   同时与现有标注集去重、校验意图合法性；
4. 把 promoted_cases.json 并入 evals/person_cases.py（或 dataset.py）后跑
   `evals/check_labels.py` 与 `evals/run_evals.py --layer rule` 验收。

安全底线：promoted 必须由人设置，脚本不会自动把模型判断当真值——
否则会把错误固化进评测集。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.intent.agent_intent import ALLOWED_INTENTS  # noqa: E402
from evals.dataset import GOLD_CASES  # noqa: E402
from evals.person_cases import PERSON_CASES  # noqa: E402

CANDIDATES = os.path.join(ROOT, "evals", "mined_candidates.json")
OUTPUT = os.path.join(ROOT, "evals", "promoted_cases.json")


def promote(path: str = CANDIDATES) -> tuple[list[dict], list[str]]:
    if not os.path.exists(path):
        return [], [f"找不到候选文件：{path}（先跑 evals/miner.py）"]
    with open(path, encoding="utf-8") as fh:
        candidates = json.load(fh)

    existing = {str(c.get("q") or "").strip()
                for c in (GOLD_CASES + PERSON_CASES)}
    out: list[dict] = []
    problems: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if not c.get("promoted"):
            continue
        q = str(c.get("q") or "").strip()
        intent = str(c.get("intent") or "").strip()
        if not q:
            problems.append("promoted 条目缺少问题文本")
            continue
        if intent not in ALLOWED_INTENTS:
            problems.append(f"promoted 条目意图非法 {intent!r}：{q!r}")
            continue
        if q in existing or q in seen:
            problems.append(f"promoted 条目与现有标注重复：{q!r}")
            continue
        seen.add(q)
        out.append({"q": q, "intent": intent,
                    "note": f"mined:{c.get('log_id')} who={c.get('who')}"})
    return out, problems


def main() -> int:
    cases, problems = promote()
    with open(OUTPUT, "w", encoding="utf-8") as fh:
        json.dump(cases, fh, ensure_ascii=False, indent=2)
    print(f"[PROMOTE] 可用标注 {len(cases)} 条 → {OUTPUT}")
    if problems:
        print("[PROMOTE] 需要人工处理：")
        for p in problems:
            print(f"  - {p}")
        return 1 if any("非法" in p for p in problems) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
