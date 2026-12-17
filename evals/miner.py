# -*- coding: utf-8 -*-
"""从运行日志挖掘候选标注样本（阶段 A-1）。

配对规则（保守，宁可漏采不可错采）：
- `[MSG] <sender>@<cid8>: <question>` 开启一个待配对窗口
- 之后 180 秒内出现的第一条 `[INTENT] ... intent=<X>` 且中间没有新的 `[MSG]` → 配对成功
- 出现新的 `[MSG]` 会丢弃上一个未配对的窗口
- 意图不在白名单、问题以 `[引用` 开头或过长 → 丢弃

挖掘结果只是「候选」，必须人工复核后 promote 进 dataset.py，
避免把模型的错误判断当成真值（这会把错误固化进评测集）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.intent.agent_intent import ALLOWED_INTENTS  # noqa: E402

_MSG_RE = re.compile(r"^\[MSG\]\s*(?P<who>[^@]*)@(?P<cid>[^:]+):\s*(?P<q>.*)$", re.S)
_INTENT_RE = re.compile(r"\[INTENT\]\s*source=(?P<src>\S+)\s+intent=(?P<intent>\w+)")
PAIR_WINDOW_SECONDS = 180
MAX_QUESTION_LEN = 120


def _parse_ts(ts: str) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return 0.0


def mine(db_path: str = "agent_logs.sqlite", limit: int = 5000) -> list[dict]:
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "select id, ts, line from console_logs order by id asc limit ?", (limit,)).fetchall()
    conn.close()

    out: list[dict] = []
    pending: dict | None = None
    for _id, ts, line in rows:
        m = _MSG_RE.match(line or "")
        if m:
            q = (m.group("q") or "").strip()
            pending = None
            if not q or q.startswith("[引用") or len(q) > MAX_QUESTION_LEN:
                continue
            pending = {"q": q, "cid": m.group("cid"), "ts": _parse_ts(ts),
                       "who": m.group("who"), "log_id": _id}
            continue
        mi = _INTENT_RE.search(line or "")
        if not mi or not pending:
            continue
        if _parse_ts(ts) - pending["ts"] > PAIR_WINDOW_SECONDS:
            pending = None
            continue
        intent = mi.group("intent")
        if intent not in ALLOWED_INTENTS:
            pending = None
            continue
        out.append({"q": pending["q"], "intent": intent, "source": mi.group("src"),
                    "cid": pending["cid"], "who": pending["who"],
                    "ts": ts, "log_id": pending["log_id"], "promoted": False})
        pending = None
    return out


def main() -> int:
    samples = mine()
    path = os.path.join(ROOT, "evals", "mined_candidates.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(samples, fh, ensure_ascii=False, indent=2)
    print(f"[MINE] 候选样本 {len(samples)} 条 → {path}")
    print("[MINE] 注意：候选未复核，禁止直接当评测真值；复核后把 promoted 置 true 并并入 dataset.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
