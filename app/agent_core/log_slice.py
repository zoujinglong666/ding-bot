# -*- coding: utf-8 -*-
"""按 trace 切出有界、脱敏的运行日志切片。

唯一归属层：
- 哪些日志属于同一回合（request_traces + journal_events + console_logs 时间窗）；
- 切片大小上限（事件数、控制台行数、字段长度、总提示长度）；
- 脱敏口径（密钥/令牌/密码/手机号/邮箱/证件号）；
- 工具循环与模型调用摘要的提取。

自我修复（``self_repair``）与后续诊断只读这里的结构化切片，
不允许各自再拼 SQL 或各自维护规则。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.agent_core.state_paths import state_path

# 默认切片边界（调用方可以覆盖；禁止无上限拉全库）。
MAX_EVENTS = 80
MAX_CONSOLE_LINES = 40
MAX_CONSOLE_LINE_CHARS = 240
MAX_EVENT_PAYLOAD_CHARS = 600
MAX_QUESTION_CHARS = 300
MAX_ANSWER_CHARS = 600
MAX_TOOL_LOOPS = 20
MAX_MODEL_CALLS = 20
MAX_PROMPT_CHARS = 6000

_SECRET_KEY_RE = re.compile(
    r"(password|passwd|pwd|token|access[_-]?token|api[_-]?key|apikey|"
    r"secret|authorization|cookie|credential)", re.I)
_TOKEN_USAGE_KEYS = {
    "tokens", "max_tokens", "total_tokens", "prompt_tokens", "completion_tokens",
    "cached_tokens", "input_tokens", "output_tokens", "reasoning_tokens",
    "token_count", "token_usage", "cached_tokens",
}


def _is_secret_key(key: Any) -> bool:
    """token 计数字段不是凭证，脱敏时不能把它们抹掉（否则切片丢失用量信号）。"""
    name = str(key or "").strip().lower()
    if name in _TOKEN_USAGE_KEYS or name.endswith("_tokens"):
        return False
    return bool(_SECRET_KEY_RE.search(name))

_ASSIGN_RE = re.compile(
    r"((?:password|passwd|pwd|token|access[_-]?token|api[_-]?key|apikey|"
    r"secret|authorization)\s*[:=]\s*)([^\s,;\"'&]+)", re.I)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I)
_QUERY_SECRET_RE = re.compile(
    r"((?:access_token|token|api_key|apikey|password|secret)=)([^&\s]+)", re.I)
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
_EMAIL_RE = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)")


@dataclass
class LogSlice:
    """一个回合的有界、脱敏日志切片。"""

    trace_id: str
    chat_id: str = ""
    ts: str = ""
    intent: str = ""
    latency_ms: int = 0
    error: str = ""
    rate_limited: bool = False
    write_denied: int = 0
    tool_failures: int = 0
    plan_tools: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    question: str = ""
    answer: str = ""
    model_error: str = ""
    has_answer_event: bool = False
    events: list[dict] = field(default_factory=list)
    tool_loops: list[dict] = field(default_factory=list)
    model_calls: list[dict] = field(default_factory=list)
    qc: dict = field(default_factory=dict)
    console: list[str] = field(default_factory=list)
    write_audits: list[dict] = field(default_factory=list)
    redaction_count: int = 0
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    def to_prompt(self, max_chars: int = MAX_PROMPT_CHARS) -> str:
        """压缩成有界提示文本（模型反思只读这一份，不再回查日志库）。"""
        compact_events = [
            {"event": e.get("event"), "payload": e.get("payload")}
            for e in self.events[:24]
        ]
        data = {
            "trace_id": self.trace_id,
            "ts": self.ts,
            "intent": self.intent,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "rate_limited": self.rate_limited,
            "tool_failures": self.tool_failures,
            "question": self.question,
            "answer": self.answer,
            "model_error": self.model_error,
            "tool_loops": self.tool_loops[:8],
            "model_calls": self.model_calls[:8],
            "reply_qc": self.qc,
            "write_audits": self.write_audits[:6],
            "events": compact_events,
            "console": self.console[:12],
        }
        # 优先收缩列表字段而不是截断 JSON 字符串（截断的 JSON 让模型反思
        # 难以解析，曾导致大量模型反思输出被判无效）；只有所有可收缩项都见底
        # 才退回硬截断。
        for _ in range(24):
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            if len(text) <= max_chars:
                return text
            for key, floor in (("events", 2), ("console", 1),
                               ("tool_loops", 1), ("model_calls", 1),
                               ("write_audits", 0)):
                value = data.get(key)
                if isinstance(value, list) and len(value) > floor:
                    data[key] = value[:max(floor, len(value) // 2)]
                    break
            else:
                if len(str(data.get("answer") or "")) > 120:
                    data["answer"] = str(data["answer"])[:120] + "…"
                elif len(str(data.get("question") or "")) > 80:
                    data["question"] = str(data["question"])[:80] + "…"
                else:
                    return text[:max_chars] + "…（切片已截断）"
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:max_chars] + "…"


def _bump(state: list[int]) -> None:
    state[0] += 1


def redact_text(text: Any, max_chars: int = 300,
                counter: list[int] | None = None) -> str:
    """字符串脱敏 + 截断（唯一实现）。"""
    raw = str(text if text is not None else "")
    if not raw:
        return ""
    count = counter if counter is not None else [0]

    def _sub(pattern: re.Pattern, repl, value: str) -> str:
        def _wrapped(match: re.Match) -> str:
            _bump(count)
            return repl(match) if callable(repl) else repl
        return pattern.sub(_wrapped, value)

    value = _sub(_BEARER_RE, lambda m: m.group(1) + "***", raw)
    value = _sub(_QUERY_SECRET_RE, lambda m: m.group(1) + "***", value)
    value = _sub(_ASSIGN_RE, lambda m: m.group(1) + "***", value)
    value = _sub(_SK_KEY_RE, "sk-***", value)
    value = _sub(_EMAIL_RE, "[邮箱]", value)
    value = _sub(_PHONE_RE, lambda m: f"{m.group(1)}****{m.group(3)}", value)
    value = _sub(_ID_CARD_RE, lambda m: f"{m.group(1)}********{m.group(2)}", value)
    if max_chars > 0 and len(value) > max_chars:
        return value[:max_chars] + "…"
    return value


def _sanitize_value(value: Any, counter: list[int], depth: int = 0,
                    max_chars: int = 300) -> Any:
    if depth > 4:
        return "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value, max_chars=max_chars, counter=counter)
    if isinstance(value, dict):
        out: dict = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= 24:
                break
            k = str(key)
            if _is_secret_key(k):
                out[k] = "***"
                _bump(counter)
                continue
            out[k] = _sanitize_value(item, counter, depth + 1, max_chars)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(x, counter, depth + 1, max_chars)
                for x in list(value)[:16]]
    return redact_text(value, max_chars=max_chars, counter=counter)


def _json_obj(text: Any) -> dict:
    if isinstance(text, dict):
        return text
    try:
        data = json.loads(text or "{}")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _parse_ts(text: Any) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _log_db_path(db_path: str | Path | None = None) -> Path:
    if db_path:
        return Path(db_path)
    env = os.getenv("AGENT_LOG_DB", "").strip()
    if env:
        return Path(env)
    return state_path("agent_logs.sqlite", "AGENT_LOG_DB")


def _build_tool_loops(events: list[dict]) -> list[dict]:
    loops: list[dict] = []
    pending: dict[str, list[dict]] = {}
    for ev in events:
        name = str(ev.get("event") or "")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        tool = str(payload.get("tool") or "")
        if name == "tool.called":
            item = {
                "index": len(loops) + 1,
                "tool": tool,
                "status": "running",
                "started_ts": ev.get("ts") or "",
                "latency_ms": None,
                "evidence_ok": None,
                "args": payload.get("args") if isinstance(payload.get("args"), dict) else {},
                "failure_kind": "",
                "failure_reason": "",
                "suggestion": "",
                "result_preview": "",
                "timeout_s": None,
            }
            loops.append(item)
            pending.setdefault(tool, []).append(item)
        elif name in ("tool.completed", "tool.failed"):
            queued = pending.get(tool) or []
            item = queued.pop(0) if queued else None
            if item is None:
                item = {
                    "index": len(loops) + 1,
                    "tool": tool,
                    "started_ts": "",
                    "args": payload.get("args") if isinstance(payload.get("args"), dict) else {},
                }
                loops.append(item)
            item["status"] = "ok" if name == "tool.completed" else "error"
            item["latency_ms"] = payload.get("latency_ms")
            item["evidence_ok"] = payload.get("evidence_ok")
            if isinstance(payload.get("args"), dict) and payload.get("args"):
                item["args"] = payload["args"]
            if payload.get("result_preview"):
                item["result_preview"] = str(payload.get("result_preview"))[:240]
            if name == "tool.failed":
                item["failure_kind"] = str(payload.get("failure_kind") or "")
                item["failure_reason"] = str(payload.get("error") or "")
                item["suggestion"] = str(payload.get("suggestion") or "")
                item["timeout_s"] = payload.get("timeout_s")
    return loops[:MAX_TOOL_LOOPS]


def _extract_model_calls(events: list[dict]) -> list[dict]:
    calls: list[dict] = []
    for ev in events:
        if ev.get("event") != "model.called":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        calls.append({
            "purpose": str(payload.get("purpose") or ""),
            "model": str(payload.get("model") or ""),
            "ok": bool(payload.get("ok", True)),
            "latency_ms": payload.get("latency_ms"),
            "error_type": str(payload.get("error_type") or ""),
            "error": str(payload.get("error") or "")[:300],
            "cancelled": bool(payload.get("cancelled")),
            "total_tokens": payload.get("total_tokens"),
        })
        if len(calls) >= MAX_MODEL_CALLS:
            break
    return calls


def build_log_slice(trace_id: str, db_path: str | Path | None = None, *,
                    max_events: int = MAX_EVENTS,
                    max_console: int = MAX_CONSOLE_LINES,
                    max_question_chars: int = MAX_QUESTION_CHARS,
                    max_answer_chars: int = MAX_ANSWER_CHARS) -> LogSlice | None:
    """按 trace_id 构造切片；trace 不存在或日志库不可读返回 None。"""
    tid = str(trace_id or "").strip()
    if not tid:
        return None
    path = _log_db_path(db_path)
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None
    conn.row_factory = sqlite3.Row
    counter = [0]
    truncated = False
    try:
        try:
            row = conn.execute(
                "select trace_id, ts, chat_id, sender, latency_ms, intent,"
                " plan_tools, tools, tool_failures, write_denied, rate_limited,"
                " error from request_traces where trace_id = ?"
                " order by id desc limit 1", (tid,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        try:
            plan_tools = json.loads(row["plan_tools"] or "[]")
            if not isinstance(plan_tools, list):
                plan_tools = []
        except Exception:
            plan_tools = []
        try:
            tools = json.loads(row["tools"] or "[]")
            if not isinstance(tools, list):
                tools = []
        except Exception:
            tools = []

        raw_events: list[dict] = []
        try:
            rows = conn.execute(
                "select ts, event, payload from journal_events"
                " where trace_id = ? order by id asc", (tid,)).fetchall()
        except sqlite3.Error:
            rows = []
        for r in rows:
            event_name = str(r["event"] or "")
            if event_name.startswith("bus."):
                continue
            payload = _sanitize_value(_json_obj(r["payload"]), counter,
                                      max_chars=MAX_EVENT_PAYLOAD_CHARS)
            raw_events.append({
                "ts": str(r["ts"] or ""),
                "event": event_name,
                "payload": payload if isinstance(payload, dict) else {},
            })
        limit_n = max(1, int(max_events))
        if len(raw_events) > limit_n:
            if limit_n <= 2:
                raw_events = raw_events[-limit_n:]
            else:
                head = max(1, limit_n // 6)
                tail = limit_n - head
                raw_events = raw_events[:head] + raw_events[-tail:]
            truncated = True

        answer_row = None
        try:
            answer_row = conn.execute(
                "select payload from journal_events where trace_id = ?"
                " and event='turn.answered' order by id desc limit 1",
                (tid,)).fetchone()
        except sqlite3.Error:
            pass
        answer_data = _json_obj(answer_row["payload"]) if answer_row else {}
        question = redact_text(answer_data.get("question") or "",
                               max_chars=max_question_chars, counter=counter)
        answer = redact_text(answer_data.get("answer") or "",
                             max_chars=max_answer_chars, counter=counter)
        model_error = redact_text(answer_data.get("model_error") or "",
                                  max_chars=160, counter=counter)

        qc: dict = {}
        for ev in raw_events:
            if ev["event"] == "reply.verify.completed":
                qc = dict(ev.get("payload") or {})
        tool_loops = _build_tool_loops(raw_events)
        model_calls = _extract_model_calls(raw_events)

        console: list[str] = []
        write_audits: list[dict] = []
        start_ts = str(raw_events[0]["ts"]) if raw_events else str(row["ts"] or "")
        end_ts = str(raw_events[-1]["ts"]) if raw_events else start_ts
        start_dt, end_dt = _parse_ts(start_ts), _parse_ts(end_ts)
        if start_dt and end_dt:
            lo = start_dt.isoformat(timespec="milliseconds")
            hi = (end_dt + timedelta(seconds=2)).isoformat(timespec="milliseconds")
            try:
                crows = conn.execute(
                    "select line from console_logs where ts >= ? and ts <= ?"
                    " order by id desc limit ?",
                    (lo, hi, max(1, int(max_console) * 3))).fetchall()
                lines = [str(r["line"] or "") for r in reversed(crows)]
                if len(lines) > max(1, int(max_console)):
                    lines = lines[-max(1, int(max_console)):]
                    truncated = True
                for line in lines:
                    text = redact_text(line, max_chars=MAX_CONSOLE_LINE_CHARS,
                                       counter=counter)
                    if text.strip():
                        console.append(text)
            except sqlite3.Error:
                console = []
            try:
                wrows = conn.execute(
                    "select ts, tool, sender, chat_id, ok, reason, payload"
                    " from write_audits where ts >= ? and ts <= ?"
                    " order by id desc limit 10", (lo, hi)).fetchall()
                for r in reversed(wrows):
                    write_audits.append({
                        "ts": str(r["ts"] or ""),
                        "tool": str(r["tool"] or ""),
                        "chat_id": str(r["chat_id"] or ""),
                        "ok": bool(r["ok"]),
                        "reason": redact_text(r["reason"] or "", max_chars=160,
                                              counter=counter),
                        "payload": _sanitize_value(
                            _json_obj(r["payload"]), counter, max_chars=160),
                    })
            except sqlite3.Error:
                write_audits = []

        return LogSlice(
            trace_id=tid,
            chat_id=str(row["chat_id"] or ""),
            ts=str(row["ts"] or ""),
            intent=str(row["intent"] or ""),
            latency_ms=int(row["latency_ms"] or 0),
            error=redact_text(row["error"] or "", max_chars=240, counter=counter),
            rate_limited=bool(row["rate_limited"]),
            write_denied=int(row["write_denied"] or 0),
            tool_failures=int(row["tool_failures"] or 0),
            plan_tools=[str(x) for x in plan_tools][:20],
            tools=[str(x) for x in tools][:20],
            question=question,
            answer=answer,
            model_error=model_error,
            has_answer_event=answer_row is not None,
            events=raw_events,
            tool_loops=tool_loops,
            model_calls=model_calls,
            qc=qc,
            console=console,
            write_audits=write_audits,
            redaction_count=int(counter[0]),
            truncated=truncated,
        )
    finally:
        conn.close()


__all__ = [
    "LogSlice", "build_log_slice", "redact_text",
    "MAX_EVENTS", "MAX_CONSOLE_LINES", "MAX_PROMPT_CHARS",
    "MAX_QUESTION_CHARS", "MAX_ANSWER_CHARS",
]
