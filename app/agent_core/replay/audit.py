# -*- coding: utf-8 -*-
"""历史日志审计：不录音也能立刻执行的差分断言。

回放器验的是「改造前后是否等价」；审计验的是「已经发生的回合有没有违反不变量」。
两者共用 `Finding`，所以同一个问题在 CI 与线上是同一个 code。

只审计能由事件序列判定的不变量（不猜语义）：
- I1 单出口：一轮对话最多一条 `turn.answered`；
- I1 有问必答：有 `turn.started` 却没有答复，至少是 warn（管理员 `/` 命令会被过滤，
  所以不能直接判 blocking）；
- I6 承诺必有状态：答复是在问用户「要不要执行」（措辞取自 `pending_action.CONFIRM_PREFIX`，
  不另造词表）却没有同 trace 的 `write.pending`——2026-12-16「问了确认、没有动作」正是这一条；
- I6 副产物：答复是「现在没有待确认的操作」（`NO_PENDING_ANSWER`），说明上一条承诺没有落状态。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.agent_core.pending_action import CONFIRM_PREFIX, NO_PENDING_ANSWER
from app.agent_core.replay.findings import BLOCKING, WARN, Finding

__all__ = ["audit_trace", "audit_rows", "audit_db", "is_confirm_ask"]


def is_confirm_ask(answer: str) -> bool:
    """答复是不是「在问用户要不要执行」。

    判据只复用确认问句的唯一构件（`CONFIRM_PREFIX`，`confirm_question` 也用同一份），
    外加「这是一句问话」。模型学着这个措辞发问时同样会命中——那正是要抓的：
    系统里没有 pending，用户回「确认」就无处可落。
    """
    text = str(answer or "").strip()
    if not text or CONFIRM_PREFIX not in text:
        return False
    return "吗？" in text or text.endswith("？") or text.endswith("?")


def _payload(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            loaded = json.loads(value)
            return loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def audit_trace(events: list[dict]) -> list[Finding]:
    """一条 trace 的事件序列（按时间序）→ 违规清单。"""
    findings: list[Finding] = []
    started = 0
    completed: dict | None = None
    answered: list[dict] = []
    pending = 0

    for raw in events or []:
        name = str((raw or {}).get("event") or "")
        payload = _payload((raw or {}).get("payload"))
        if name == "turn.started":
            started += 1
        elif name == "turn.completed":
            completed = payload
        elif name == "turn.answered":
            answered.append(payload)
        elif name == "write.pending":
            pending += 1

    if len(answered) > 1:
        findings.append(Finding(
            "multiple_answers", BLOCKING,
            f"同一轮出现 {len(answered)} 条答复（单出口被绕过）"))
    if started and not answered:
        error = str((completed or {}).get("error") or "")
        findings.append(Finding(
            "turn_without_answer", WARN,
            f"回合结束但没有记录任何答复（error={error or '-'}）"))

    for item in answered:
        answer = str(item.get("answer") or "")
        if is_confirm_ask(answer) and not pending:
            findings.append(Finding(
                "confirmation_without_pending", BLOCKING,
                "发出了确认问句，但同 trace 没有 write.pending（用户回「确认」无处可续）",
                {"answer": answer[:200]}))
        if NO_PENDING_ANSWER in answer:
            findings.append(Finding(
                "ack_without_pending", WARN,
                "用户确认时没有可执行动作（上一轮可能只承诺、没落状态；也可能是随口确认）",
                {"answer": answer[:200]}))
    return findings


def audit_rows(rows, *, limit: int = 2000) -> dict[str, list[Finding]]:
    """[(trace_id, event, payload), ...] → {trace_id: findings}（只保留有违规的）。"""
    grouped: dict[str, list[dict]] = {}
    for trace_id, event, payload in rows or []:
        grouped.setdefault(str(trace_id or "-"), []).append(
            {"event": event, "payload": payload})
        if len(grouped) > limit:
            break
    out: dict[str, list[Finding]] = {}
    for trace_id, events in grouped.items():
        findings = audit_trace(events)
        if findings:
            out[trace_id] = findings
    return out


def audit_db(path: str | Path, *, since: str = "", limit: int = 5000,
             traces: list[str] | None = None) -> dict[str, list[Finding]]:
    """只读打开 agent_logs.sqlite，按 trace 审计最近的事件。"""
    db = Path(path)
    if not db.exists():
        return {}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        sql = "select trace_id, event, payload from journal_events"
        clauses, params = [], []
        if since:
            clauses.append("ts >= ?")
            params.append(str(since))
        if traces:
            clauses.append(f"trace_id in ({','.join('?' for _ in traces)})")
            params.extend(str(t) for t in traces)
        if clauses:
            sql += " where " + " and ".join(clauses)
        sql += " order by id"
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return audit_rows(rows, limit=limit)
