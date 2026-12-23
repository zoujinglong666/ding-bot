# -*- coding: utf-8 -*-
"""答复日志分析面板：按天展示 turn.answered，并给出可解释的运行侧扣分。

用法：
    python -X utf8 evals/answer_dashboard.py
    # 浏览器打开 http://127.0.0.1:8765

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


def main() -> None:
    parser = argparse.ArgumentParser(description="答复日志分析面板")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int,
                        default=int(os.getenv("ANSWER_DASHBOARD_PORT", "8765")))
    args = parser.parse_args()
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/api/data", api_data)
    app.router.add_post("/api/feedback", api_feedback)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
