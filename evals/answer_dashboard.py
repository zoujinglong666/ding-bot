# -*- coding: utf-8 -*-
"""答复日志分析面板：按天展示 turn.answered，并给出可解释的运行侧扣分。

用法：
    python -X utf8 evals/answer_dashboard.py
    # 浏览器打开 http://127.0.0.1:8765 （答复评分台）
    # 执行日志面板：http://127.0.0.1:8765/logs

说明：
- 只读 agent_logs.sqlite，不写任何业务库；
- 基础分来自运行证据（模型异常 / 链路错误 / 工具失败 / 耗时 / 空答复）；
- 命中 evals/answer_cases.json 的真实答复会叠加确定性判分；
- 未命中评测用例的答复不做语义评分，避免把推测当成事实。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aiohttp import web  # noqa: E402

from app.agent_core.state_paths import state_path  # noqa: E402
from evals.answer_eval import check_case, load_cases, normalize  # noqa: E402

HERE = Path(__file__).resolve().parent
HTML_FILE = HERE / "answer_dashboard.html"
LOG_PANEL_FILE = HERE / "execution_log_panel.html"
DB_PATH = state_path("agent_logs.sqlite", "AGENT_LOG_DB")
FEEDBACK_DB = state_path("answer_feedback.sqlite", "ANSWER_FEEDBACK_DB")
# 2026-12-23：FEEDBACK_TAGS（人工反馈分类枚举）已无引用——反馈标签目前由前端自由填写，
# 这里留着只会让人以为有一份受控标签表在生效。


def _feedback_key(row: dict) -> str:
    trace_id = str(row.get("trace_id") or "").strip()
    if trace_id and trace_id != "-":
        return f"trace:{trace_id}"
    return f"ts:{row.get('ts') or ''}"


def _load_feedback() -> dict[str, dict]:
    if not FEEDBACK_DB.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{FEEDBACK_DB}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "select row_key, rating, tags, note, updated_at from answer_feedback"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    result: dict[str, dict] = {}
    for row in rows:
        try:
            tags = json.loads(row["tags"] or "[]")
        except Exception:
            tags = []
        result[str(row["row_key"])] = {
            "rating": int(row["rating"] or 0),
            "tags": tags if isinstance(tags, list) else [],
            "note": str(row["note"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }
    return result


def _save_feedback(key: str, rating: int, tags: list[str], note: str) -> bool:
    if not key:
        return False
    if rating not in (1, 2, 3, 4, 5):
        return False
    clean_tags = [str(tag)[:30] for tag in tags or [] if str(tag).strip()]
    note = str(note or "")[:2000]
    FEEDBACK_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(FEEDBACK_DB, timeout=10)
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS answer_feedback (
                row_key TEXT PRIMARY KEY,
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                tags TEXT NOT NULL DEFAULT '[]',
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
        """)
        conn.execute("""
            INSERT INTO answer_feedback(row_key,rating,tags,note,updated_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(row_key) DO UPDATE SET
                rating=excluded.rating,
                tags=excluded.tags,
                note=excluded.note,
                updated_at=excluded.updated_at
        """, (key, int(rating), json.dumps(clean_tags, ensure_ascii=False),
              note, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
        return True
    finally:
        conn.close()


def _load_traces(conn: sqlite3.Connection) -> dict[str, dict]:
    traces: dict[str, dict] = {}
    for row in conn.execute(
        "select trace_id, sender, latency_ms, intent, tools, tool_failures, error "
        "from request_traces"
    ):
        trace_id, sender, latency, intent, tools, failures, error = row
        try:
            tool_names = json.loads(tools or "[]")
        except Exception:
            tool_names = []
        traces[str(trace_id)] = {
            "sender": sender or "",
            "latency_ms": int(latency or 0),
            "intent": intent or "",
            "tools": tool_names if isinstance(tool_names, list) else [],
            "tool_failures": int(failures or 0),
            "error": error or "",
        }
    return traces


def _load_answers() -> list[dict]:
    if not DB_PATH.exists():
        return []
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        traces = _load_traces(conn)
        rows: list[dict] = []
        sql = ("select ts, trace_id, payload from journal_events "
               "where event='turn.answered' order by ts desc")
        for ts, trace_id, payload in conn.execute(sql):
            try:
                data = json.loads(payload or "{}")
            except Exception:
                continue
            trace = traces.get(trace_id or "")
            answer = str(data.get("answer") or "")
            question = str(data.get("question") or "")
            intent = str(data.get("intent") or "") or (trace or {}).get("intent", "")
            rows.append({
                "ts": ts,
                "date": str(ts)[:10],
                "trace_id": trace_id or "",
                "question": question,
                "answer": answer,
                "intent": intent,
                "sender": (trace or {}).get("sender", ""),
                "latency_ms": int((trace or {}).get("latency_ms") or 0),
                "tools": (trace or {}).get("tools") or [],
                "tool_failures": int((trace or {}).get("tool_failures") or 0),
                "error": str((trace or {}).get("error") or ""),
                "model_error": str(data.get("model_error") or ""),
            })
            rows[-1]["key"] = _feedback_key(rows[-1])
        return rows
    finally:
        conn.close()


def _score_rows(rows: list[dict]) -> None:
    cases = load_cases()
    case_by_q: dict[str, dict] = {}
    for case in cases:
        key = normalize(case.get("q") or "").strip("！!。.？?、,，")
        if key:
            case_by_q.setdefault(key, case)

    for row in rows:
        score = 100
        reasons: list[str] = []
        if not row["answer"].strip():
            score -= 60
            reasons.append("答复为空")
        if row["model_error"]:
            score -= 25
            reasons.append(f"模型异常：{row['model_error']}")
        if row["error"]:
            score -= 40
            reasons.append(f"链路错误：{row['error']}")
        if row["tool_failures"]:
            score -= 20
            reasons.append(f"工具失败 {row['tool_failures']} 次")
        if row["latency_ms"] >= 60_000:
            score -= 20
            reasons.append("响应超过 60 秒")
        elif row["latency_ms"] >= 30_000:
            score -= 10
            reasons.append("响应超过 30 秒")

        key = normalize(row["question"]).strip("！!。.？?、,，")
        case = case_by_q.get(key)
        if case:
            detail = check_case(case, row["answer"])
            row["case_id"] = case.get("id")
            row["case_verdict"] = detail.get("verdict")
            if detail.get("violations"):
                score -= 50
                reasons.append("命中禁止项：" + "、".join(detail["violations"]))
            if detail.get("missing_facts"):
                score -= 20
                reasons.append("缺事实：" + "、".join(
                    "/".join(g) if isinstance(g, list) else str(g)
                    for g in detail["missing_facts"]))
            if detail.get("missing_cover"):
                score -= 20
                reasons.append("缺覆盖：" + "、".join(
                    "/".join(g) if isinstance(g, list) else str(g)
                    for g in detail["missing_cover"]))
            if detail.get("verdict") == "fail_should_abstain":
                score -= 20
                reasons.append("应弃权未弃权")
            if detail.get("verdict") == "fail_empty":
                score -= 30
                reasons.append("应答复为空")
            if detail.get("verdict") == "pass" and not reasons:
                reasons.append("命中评测用例且通过")

        row["score"] = max(0, min(100, score))
        row["reasons"] = reasons or ["无运行异常；未命中评测用例，仅按运行信号打分"]


def _apply_feedback(rows: list[dict]) -> None:
    feedback = _load_feedback()
    for row in rows:
        item = feedback.get(row["key"]) or {}
        row["feedback"] = {
            "rating": int(item.get("rating") or 0),
            "tags": item.get("tags") or [],
            "note": item.get("note") or "",
            "updated_at": item.get("updated_at") or "",
        }


def _summarize(rows: list[dict]) -> list[dict]:
    by_day: dict[str, list[dict]] = {}
    for row in rows:
        by_day.setdefault(row["date"], []).append(row)
    days = []
    for date, items in sorted(by_day.items(), reverse=True):
        days.append({
            "date": date,
            "total": len(items),
            "avg_score": round(sum(x["score"] for x in items) / len(items)),
            "model_errors": sum(bool(x["model_error"]) for x in items),
            "tool_failures": sum(x["tool_failures"] for x in items),
            "errors": sum(bool(x["error"]) for x in items),
            "avg_latency_ms": round(sum(x["latency_ms"] for x in items) / len(items)),
            "feedback_count": sum(bool(x["feedback"]["rating"]) for x in items),
            "avg_human_score": (
                round(sum(x["feedback"]["rating"] for x in items
                          if x["feedback"]["rating"]) /
                      max(1, sum(bool(x["feedback"]["rating"]) for x in items)))
                if any(x["feedback"]["rating"] for x in items) else None),
        })
    return days


async def index(_: web.Request) -> web.Response:
    return web.Response(text=HTML_FILE.read_text(encoding="utf-8"),
                        content_type="text/html")


async def api_data(_: web.Request) -> web.Response:
    rows = _load_answers()
    _apply_feedback(rows)
    _score_rows(rows)
    return web.Response(
        text=json.dumps({"days": _summarize(rows), "answers": rows},
                        ensure_ascii=False),
        content_type="application/json")


async def api_feedback(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.Response(text=json.dumps({"ok": False, "error": "invalid_json"}),
                            content_type="application/json", status=400)
    key = str(body.get("key") or "").strip()
    rating = int(body.get("rating") or 0)
    tags = body.get("tags") if isinstance(body.get("tags"), list) else []
    note = str(body.get("note") or "")
    if not _save_feedback(key, rating, tags, note):
        return web.Response(text=json.dumps({"ok": False, "error": "invalid_input"}),
                            content_type="application/json", status=400)
    return web.Response(text=json.dumps({"ok": True}),
                        content_type="application/json")


# ==================== 执行日志面板（journal 时间线） ====================
# 数据源与评分台相同：只读 agent_logs.sqlite 的 request_traces / journal_events /
# console_logs；不改业务库、不触发任何业务动作。轨迹详情按 trace_id 聚合成
# 「统计卡片 + 诊断摘要 + 执行时间线」供前端渲染。

_EVENT_TITLES = {
    "turn.started": "会话开始",
    "trigger.message": "触发消息",
    "bus.trigger.message": "事件总线转发",
    "content.analyzed": "内容语义分析",
    "stage.completed": "阶段完成",
    "model.called": "模型调用",
    "intent.decided": "意图裁决",
    "context.built": "上下文构建",
    "memory.recall": "记忆召回",
    "tool.called": "工具调用开始",
    "tool.completed": "工具调用完成",
    "tool.failed": "工具调用失败",
    "turn.completed": "回合完成",
    "turn.answered": "最终答复",
    "write.pending": "写操作挂起",
    "write.executed": "写操作执行",
    "write.pending_answer": "写操作待确认",
    "write.confirmed": "写操作已确认",
    "write.cancelled": "写操作取消",
    "write.denied": "写操作被拒绝",
    "coverage.gap": "覆盖缺口",
}


def _parse_ts(text: str) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _json_obj(text: str) -> dict:
    try:
        data = json.loads(text or "{}")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _event_status(event: str, data: dict) -> str:
    if event in ("tool.failed", "write.denied", "write.cancelled", "coverage.gap"):
        return "error"
    if event == "model.called" and not data.get("ok", True):
        return "error"
    if event == "tool.completed" and data.get("evidence_ok") is False:
        return "warn"
    if event == "turn.completed" and data.get("error"):
        return "error"
    if event == "turn.answered" and (
            "处理时间已用完" in str(data.get("answer") or "")
            or "模型服务这次异常" in str(data.get("answer") or "")):
        return "warn"
    if event == "stage.completed" and data.get("error_type"):
        return "error"
    if event in ("tool.completed", "stage.completed", "model.called", "turn.completed"):
        return "ok"
    return "info"


def _event_summary(event: str, data: dict) -> str:
    if event == "stage.completed":
        extra = data.get("tag") or data.get("reason") or ""
        return f"stage={data.get('stage', '')} {data.get('action', '')} {extra}".strip()
    if event == "model.called":
        return (f"purpose={data.get('purpose', '')} model={data.get('model', '')} "
                f"{data.get('latency_ms', 0)}ms tokens={data.get('total_tokens', '-')}")
    if event == "intent.decided":
        dec = data.get("decision") if isinstance(data.get("decision"), dict) else {}
        return (f"intent={dec.get('intent', '')} route={dec.get('route', '')} "
                f"confidence={dec.get('confidence', '-')}")
    if event in ("tool.called", "tool.completed", "tool.failed"):
        return f"{data.get('tool', '')} {data.get('latency_ms', '')}".strip()
    if event == "content.analyzed":
        sem = data.get("semantics") if isinstance(data.get("semantics"), dict) else {}
        return (f"intent={sem.get('intent', '')} scope={sem.get('scope', '')} "
                f"command={sem.get('command', '')}")
    if event == "memory.recall":
        return (f"atoms={data.get('atoms', 0)} latency={data.get('latency_ms', 0)}ms")
    if event == "turn.answered":
        q = str(data.get("question") or "")
        return q[:120]
    if event == "turn.completed":
        stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
        return " / ".join(f"{k}:{v}ms" for k, v in stages.items())
    return ""


def _load_log_traces(limit: int = 80, query: str = "") -> list[dict]:
    """最近 trace 列表（含问题摘要/成功率信号）；按 ts 倒序。"""
    if not DB_PATH.exists():
        return []
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "select trace_id, ts, sender, latency_ms, intent, plan_tools, tools,"
            " tool_failures, write_denied, rate_limited, error "
            "from request_traces order by id desc limit ?",
            (max(1, min(500, int(limit) * 3)),),
        ).fetchall()
        answers: dict[str, dict] = {}
        for r in conn.execute(
                "select trace_id, payload from journal_events "
                "where event='turn.answered' order by id desc limit 600"):
            tid = str(r["trace_id"] or "")
            if tid and tid not in answers:
                answers[tid] = _json_obj(r["payload"])
        out: list[dict] = []
        needle = str(query or "").strip().lower()
        for row in rows:
            tid = str(row["trace_id"] or "")
            ans = answers.get(tid) or {}
            question = str(ans.get("question") or "")
            answer = str(ans.get("answer") or "")
            if needle and needle not in (tid + question + str(row["intent"] or "")
                                         + answer).lower():
                continue
            try:
                tools = json.loads(row["tools"] or "[]")
            except Exception:
                tools = []
            warn = bool(row["error"] or row["tool_failures"]
                        or "处理时间已用完" in answer
                        or "模型服务这次异常" in answer or ans.get("model_error"))
            out.append({
                "trace_id": tid,
                "ts": str(row["ts"] or ""),
                "sender": str(row["sender"] or ""),
                "intent": str(row["intent"] or ""),
                "latency_ms": int(row["latency_ms"] or 0),
                "tools": tools if isinstance(tools, list) else [],
                "tool_failures": int(row["tool_failures"] or 0),
                "error": str(row["error"] or ""),
                "question": question[:160],
                "answer_preview": answer[:160],
                "status": "error" if row["error"] else ("warn" if warn else "ok"),
            })
            if len(out) >= max(1, min(500, int(limit))):
                break
        return out
    finally:
        conn.close()


def _trace_events(conn: sqlite3.Connection, trace_id: str) -> list[dict]:
    rows = conn.execute(
        "select id, ts, event, payload from journal_events "
        "where trace_id = ? order by id asc", (trace_id,)).fetchall()
    parsed: list[tuple[int, str, datetime | None, str, dict]] = []
    for r in rows:
        dt = _parse_ts(r["ts"])
        parsed.append((int(r["id"]), str(r["ts"] or ""), dt,
                       str(r["event"] or ""), _json_obj(r["payload"])))
    base = next((x[2] for x in parsed if x[2] is not None), None)
    events: list[dict] = []
    for eid, ts, dt, event, data in parsed:
        offset = int((dt - base).total_seconds() * 1000) if (dt and base) else None
        latency = data.get("latency_ms")
        try:
            latency = int(latency) if latency is not None else None
        except (TypeError, ValueError):
            latency = None
        events.append({
            "id": eid,
            "ts": ts,
            "offset_ms": offset,
            "event": event,
            "title": _EVENT_TITLES.get(event, event),
            "summary": _event_summary(event, data),
            "status": _event_status(event, data),
            "latency_ms": latency,
            "payload": data,
        })
    return events


def _diagnose_trace(meta: dict, stats: dict, events: list[dict],
                    answer: str) -> list[dict]:
    """把可解释的慢/错原因总结成诊断条目（与截图「慢在哪/诊断」对齐）。"""
    notes: list[dict] = []

    def add(level: str, title: str, detail: str) -> None:
        notes.append({"level": level, "title": title, "detail": detail})

    stages = meta.get("stages") or {}
    if isinstance(stages, dict):
        slow_stages = [(k, int(v or 0)) for k, v in stages.items()
                       if int(v or 0) >= 5000]
        for name, ms in sorted(slow_stages, key=lambda x: -x[1])[:4]:
            add("warn", f"阶段 {name} 耗时 {ms} ms",
                "该阶段超过 5 秒，是本次总耗时的主要来源")
    for ev in events:
        if ev["event"] == "model.called" and not ev["payload"].get("ok", True):
            add("error", f"模型调用失败（{ev['payload'].get('purpose', '')}）",
                json.dumps(ev["payload"], ensure_ascii=False)[:240])
        if ev["event"] == "stage.completed" and ev["payload"].get("error_type"):
            add("error", f"阶段异常（{ev['payload'].get('stage', '')}）",
                str(ev["payload"].get("error_type")))
    if meta.get("tool_failures"):
        add("error", f"工具失败 {meta.get('tool_failures')} 次",
            "失败的工具结果不算证据、不缓存；检查工具权限/参数/上游接口")
    if meta.get("error"):
        add("error", "链路错误", str(meta.get("error")))
    if "处理时间已用完" in (answer or ""):
        add("warn", "触发处理时间上限",
            "ReAct 在剩余预算 ≤5s 时停止并返回「处理时间已用完」")
    if "模型服务这次异常" in (answer or "") or "模型服务账户余额不足" in (answer or ""):
        add("error", "模型链路异常", "答复里包含模型异常/余额不足说明，请检查模型服务")
    if meta.get("rate_limited"):
        add("warn", "本轮触发模型限流", "429 冷却期间走降级答复")
    if not notes:
        add("ok", "未发现明显异常", "所有阶段与工具调用均在阈值内")
    return notes


def _load_trace_detail(trace_id: str) -> dict | None:
    if not DB_PATH.exists() or not str(trace_id or "").strip():
        return None
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "select trace_id, ts, sender, latency_ms, intent, plan_tools, tools,"
            " tool_failures, write_denied, rate_limited, error "
            "from request_traces where trace_id = ? order by id desc limit 1",
            (trace_id,)).fetchone()
        if row is None:
            return None
        events = _trace_events(conn, trace_id)
        answer_row = conn.execute(
            "select payload from journal_events where trace_id = ? "
            "and event='turn.answered' order by id desc limit 1",
            (trace_id,)).fetchone()
        answer_data = _json_obj(answer_row["payload"]) if answer_row else {}
        completed_row = conn.execute(
            "select payload from journal_events where trace_id = ? "
            "and event='turn.completed' order by id desc limit 1",
            (trace_id,)).fetchone()
        completed = _json_obj(completed_row["payload"]) if completed_row else {}
        console = [str(r["line"] or "") for r in conn.execute(
            "select line from console_logs where line like ? order by id desc limit 80",
            (f"%trace={trace_id}%",)).fetchall()]
        console.reverse()
        try:
            tools = json.loads(row["tools"] or "[]")
        except Exception:
            tools = []
        try:
            plan_tools = json.loads(row["plan_tools"] or "[]")
        except Exception:
            plan_tools = []
        model_events = [e for e in events if e["event"] == "model.called"]
        tool_starts = [e for e in events if e["event"] == "tool.called"]
        tool_latencies = [e["latency_ms"] for e in events
                          if e["event"] in ("tool.completed", "tool.failed")
                          and e["latency_ms"] is not None]
        slowest = max(tool_latencies) if tool_latencies else 0
        stats = {
            "total_ms": int(row["latency_ms"] or 0),
            "model_rounds": len(model_events),
            "tool_calls": len(tool_starts) or len(tools),
            "tool_failures": int(row["tool_failures"] or 0),
            "slowest_tool_ms": slowest,
            "events": len(events),
        }
        stages = completed.get("stages") if isinstance(completed.get("stages"), dict) else {}
        if not stages:
            # 有些回合在 turn.completed 之前结束/异常：从 stage.completed 事件兜底还原阶段耗时
            stages = {}
            for ev in events:
                if ev["event"] != "stage.completed":
                    continue
                p = ev.get("payload") or {}
                if p.get("stage"):
                    stages[str(p["stage"])] = int(p.get("latency_ms") or 0)
        meta = {
            "trace_id": str(row["trace_id"] or ""),
            "ts": str(row["ts"] or ""),
            "sender": str(row["sender"] or ""),
            "intent": str(row["intent"] or ""),
            "latency_ms": int(row["latency_ms"] or 0),
            "tools": tools if isinstance(tools, list) else [],
            "plan_tools": plan_tools if isinstance(plan_tools, list) else [],
            "tool_failures": int(row["tool_failures"] or 0),
            "write_denied": int(row["write_denied"] or 0),
            "rate_limited": int(row["rate_limited"] or 0),
            "error": str(row["error"] or ""),
            "stages": stages,
            "question": str(answer_data.get("question") or ""),
            "answer": str(answer_data.get("answer") or ""),
            "model_error": str(answer_data.get("model_error") or ""),
        }
        return {
            "meta": meta,
            "stats": stats,
            "diagnosis": _diagnose_trace(meta, stats, events, meta["answer"]),
            "events": events,
            "console": console,
        }
    finally:
        conn.close()


async def logs_page(_: web.Request) -> web.Response:
    return web.Response(text=LOG_PANEL_FILE.read_text(encoding="utf-8"),
                        content_type="text/html")


async def api_log_traces(request: web.Request) -> web.Response:
    limit = request.query.get("limit", "80")
    try:
        limit = int(limit)
    except ValueError:
        limit = 80
    query = str(request.query.get("q") or "")
    rows = _load_log_traces(limit=limit, query=query)
    return web.Response(
        text=json.dumps({"traces": rows}, ensure_ascii=False),
        content_type="application/json")


async def api_log_trace(request: web.Request) -> web.Response:
    trace_id = str(request.match_info.get("trace_id") or "").strip()
    detail = _load_trace_detail(trace_id)
    if detail is None:
        return web.Response(
            text=json.dumps({"error": "trace_not_found", "trace_id": trace_id},
                            ensure_ascii=False),
            content_type="application/json", status=404)
    return web.Response(text=json.dumps(detail, ensure_ascii=False),
                        content_type="application/json")


def main() -> None:
    parser = argparse.ArgumentParser(description="答复日志分析面板")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int,
                        default=int(os.getenv("ANSWER_DASHBOARD_PORT", "8765")))
    args = parser.parse_args()
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/logs", logs_page)
    app.router.add_get("/api/data", api_data)
    app.router.add_post("/api/feedback", api_feedback)
    app.router.add_get("/api/logs/traces", api_log_traces)
    app.router.add_get("/api/logs/trace/{trace_id}", api_log_trace)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
