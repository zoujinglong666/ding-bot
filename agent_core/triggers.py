# -*- coding: utf-8 -*-
"""统一触发层：把「可能让机器人开口的理由」归一成结构化事件。

第一阶段只做观测，零行为改变：emit_trigger 只记录事件，不触发任何回复。
事件写入 journal_events（SQLite，跨进程共享），同时广播到进程内 EventBus
供后续 SpeakGate 订阅；push_bot / reply_bot 两个独立进程通过同一张表互通。

事件带 salience（固有显著度）和 evidence（可追溯来源），
不做正则判定——「要不要说」留给后续的 状态 + LLM 决策层。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .journal import emit as journal_emit
from .log_store import DB_PATH

# 第一阶段已接入的触发类型
TRIGGER_MESSAGE = "message"
TRIGGER_REMINDER = "reminder"
TRIGGER_CLOCK = "clock"
TRIGGER_RELEVANCE = "relevance"  # 语义上涉及机器人（非 @），触发主动接话

# 后续阶段预留（仅常量，第一阶段不产出）
TRIGGER_COMMITMENT_DUE = "commitment_due"
TRIGGER_MEMORY_CONFLICT = "memory_conflict"
TRIGGER_MEMBER_ABSENT = "member_absent"
TRIGGER_UNANSWERED = "unanswered"

ALL_KINDS = frozenset({
    TRIGGER_MESSAGE, TRIGGER_REMINDER, TRIGGER_CLOCK, TRIGGER_RELEVANCE,
    TRIGGER_COMMITMENT_DUE, TRIGGER_MEMORY_CONFLICT,
    TRIGGER_MEMBER_ABSENT, TRIGGER_UNANSWERED,
})

# 固有显著度：事件本身的重要程度基线，不含状态与上下文加权
DEFAULT_SALIENCE = {
    TRIGGER_MESSAGE: 0.5,
    TRIGGER_REMINDER: 0.7,
    TRIGGER_CLOCK: 0.3,
    TRIGGER_RELEVANCE: 0.8,
}


@dataclass(frozen=True)
class TriggerEvent:
    kind: str
    source: str
    chat_id: str = ""
    actor: str = ""
    salience: float = 0.5
    evidence: dict[str, Any] = field(default_factory=dict)
    ts: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "source": self.source,
            "chat_id": self.chat_id,
            "actor": self.actor,
            "salience": round(float(self.salience), 3),
            "evidence": self.evidence,
            "ts": self.ts or datetime.now().isoformat(timespec="milliseconds"),
        }


def emit_trigger(kind: str, source: str, *, chat_id: str = "", actor: str = "",
                 salience: float | None = None, evidence: dict[str, Any] | None = None,
                 publish_bus: bool = True) -> TriggerEvent:
    """记录一个触发事件；不产生任何回复行为。

    写入 journal_events 保证跨进程可观测；广播 EventBus 供后续订阅。
    任何异常都不影响主流程（纯旁路观测）。
    """
    if kind not in ALL_KINDS:
        raise ValueError(f"未知触发类型 {kind}")
    event = TriggerEvent(
        kind=kind,
        source=str(source or ""),
        chat_id=str(chat_id or ""),
        actor=str(actor or ""),
        salience=(float(salience) if salience is not None
                  else DEFAULT_SALIENCE.get(kind, 0.5)),
        evidence=dict(evidence or {}),
        ts=datetime.now().isoformat(timespec="milliseconds"),
    )
    payload = event.payload()
    try:
        journal_emit(f"trigger.{kind}", **payload)
    except Exception as exc:
        print(f"[TRIGGER] 落库失败（不影响主流程）: {exc}")
    if publish_bus:
        try:
            from .event_bus import BUS
            BUS.publish(f"trigger.{kind}", payload)
        except Exception:
            pass
    return event


def recent_triggers(limit: int = 50, kind: str = "",
                    chat_id: str = "") -> list[dict[str, Any]]:
    """查询最近的触发事件；跨进程读同一 SQLite。

    chat_id 过滤放在 Python 层，避免依赖 SQLite JSON1 扩展。
    """
    size = int(max(1, min(int(limit), 500)))
    clauses = ["event LIKE 'trigger.%'"]
    params: list[Any] = []
    if kind:
        clauses.append("event = ?")
        params.append(f"trigger.{kind}")
    params.append(size * 3 if chat_id else size)
    try:
        with sqlite3.connect(str(DB_PATH), timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT ts, event, payload FROM journal_events "
                f"WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
    except sqlite3.Error:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except (ValueError, TypeError):
            payload = {}
        if chat_id and str(payload.get("chat_id") or "") != chat_id:
            continue
        out.append({"ts": row["ts"], "event": row["event"], **payload})
        if len(out) >= size:
            break
    return out


def _main() -> None:
    parser = argparse.ArgumentParser(description="查询统一触发层事件")
    parser.add_argument("--recent", type=int, default=20, help="显示最近 N 条（默认 20）")
    parser.add_argument("--kind", default="", help="按类型过滤：message/reminder/clock")
    parser.add_argument("--chat", default="", help="按群 ID 过滤")
    args = parser.parse_args()
    for row in recent_triggers(args.recent, args.kind, args.chat):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    _main()
