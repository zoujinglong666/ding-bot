# -*- coding: utf-8 -*-
"""主动发言反馈学习层：用真实反应校准 speak_gate 的成本乘数。

闭环：
  speak_gate 决策 → 发言 → 记录 pending feedback → 观察用户后续反应
  → 归类为 positive/negative/ignored/missed → 按 (场景, signal) 桶统计
  → 产出成本校准乘数 → speak_gate 下次决策自动应用

这是「主动学习分析能力」的核心：成本不再是我拍脑袋定的常数，
而是从群里的真实互动中学出来的。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .state_paths import state_path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "feedback.sqlite"
_LOCK = threading.RLock()
_INITIALIZED: set[str] = set()

POSITIVE = "positive"   # 用户继续对话/正面回应 → 该场景 FP 成本被高估了
NEGATIVE = "negative"   # 用户说"别烦/闭嘴" → 该场景 FP 成本被低估了
IGNORED = "ignored"     # 发言后无人理 →  neutral 证据
MISSED = "missed"       # 之前 suppress 后用户抱怨"怎么不说话" → FN 成本被低估
_FEEDBACKS = frozenset({POSITIVE, NEGATIVE, IGNORED, MISSED})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS proactive_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    scenario TEXT NOT NULL DEFAULT 'default',
    signal TEXT NOT NULL DEFAULT 'neutral',
    action TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fb_bucket
    ON proactive_feedback(scenario, signal, created_at);
CREATE INDEX IF NOT EXISTS idx_fb_decision ON proactive_feedback(decision_id);
"""


def _db_path() -> str:
    return str(state_path("feedback.sqlite", "FEEDBACK_DB"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if path not in _INITIALIZED:
        with _LOCK:
            conn.executescript(_SCHEMA)
            conn.commit()
            _INITIALIZED.add(path)
    return conn


def record(decision_id: int, action: str, *, chat_id: str = "", actor: str = "",
           scenario: str = "default", signal: str = "neutral",
           feedback: str, now: float | None = None) -> bool:
    """记录一条反馈；非法类型或重复记录返回 False。

    same decision_id + feedback 只记一次，防止轮询重复写入。
    """
    if feedback not in _FEEDBACKS:
        return False
    moment = float(now) if now is not None else time.time()
    with _LOCK, _connect() as conn:
        exists = conn.execute(
            "SELECT id FROM proactive_feedback WHERE decision_id=? AND feedback=?",
            (int(decision_id), feedback),
        ).fetchone()
        if exists:
            return False
        conn.execute(
            "INSERT INTO proactive_feedback(decision_id,chat_id,actor,scenario,signal,"
            "action,feedback,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (int(decision_id), str(chat_id or ""), str(actor or ""),
             str(scenario or "default"), str(signal or "neutral"),
             str(action or ""), feedback, moment),
        )
        return True


def bucket_stats(scenario: str, signal: str, window_days: int = 14) -> dict[str, int]:
    """统计某 (场景, signal) 桶的反馈分布。"""
    since = time.time() - window_days * 86400
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT feedback, action, COUNT(*) AS n FROM proactive_feedback "
            "WHERE scenario=? AND signal=? AND created_at>=? GROUP BY feedback, action",
            (scenario, signal, since),
        ).fetchall()
    stats = {"positive": 0, "negative": 0, "ignored": 0, "missed": 0,
             "tp": 0, "fp": 0, "fn": 0}
    for row in rows:
        fb, action, n = str(row["feedback"]), str(row["action"]), int(row["n"])
        stats[fb] = stats.get(fb, 0) + n
        if fb == POSITIVE and action == "speak":
            stats["tp"] += n
        elif fb == NEGATIVE and action == "speak":
            stats["fp"] += n
        elif fb == MISSED and action == "suppress":
            stats["fn"] += n
    return stats


def learned_multipliers(scenario: str, signal: str, *,
                        min_samples: int = 3,
                        fp_weight: float = 0.4,
                        fn_weight: float = 0.6,
                        window_days: int = 14) -> tuple[float, float]:
    """从反馈中学出 (FP乘数, FN乘数)。

    误报多 → FP 乘数上升（更保守）；漏报多 → FN 乘数上升（更主动）。
    样本不足时返回 (1.0, 1.0)，不让少量噪声带偏。
    """
    s = bucket_stats(scenario, signal, window_days)
    samples = s["tp"] + s["fp"] + s["fn"]
    if samples < min_samples:
        return 1.0, 1.0
    fp_mult = 1.0 + fp_weight * (s["fp"] / samples)
    fn_mult = 1.0 + fn_weight * (s["fn"] / samples)
    return max(0.5, min(2.5, fp_mult)), max(0.5, min(3.0, fn_mult))


def recent_feedback(limit: int = 50) -> list[dict[str, Any]]:
    """审计入口：读回最近反馈。"""
    size = int(max(1, min(int(limit), 500)))
    try:
        with _LOCK, _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM proactive_feedback ORDER BY id DESC LIMIT ?", (size,)
            ).fetchall()
    except sqlite3.Error:
        return []
    return [dict(row) for row in rows]
