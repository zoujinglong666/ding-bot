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
import asyncio
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aiohttp import web  # noqa: E402

from app.agent_core.pipeline.degrade import OPTIONAL_MODEL_PURPOSES  # noqa: E402
from app.agent_core.self_repair import KIND_LABELS as _SELF_REPAIR_KIND_CN  # noqa: E402
from app.agent_core.state_paths import state_path  # noqa: E402
from evals.answer_eval import check_case, load_cases, normalize  # noqa: E402

HERE = Path(__file__).resolve().parent
HTML_FILE = HERE / "answer_dashboard.html"
LOG_PANEL_FILE = HERE / "execution_log_panel.html"
DB_PATH = state_path("agent_logs.sqlite", "AGENT_LOG_DB")
FEEDBACK_DB = state_path("answer_feedback.sqlite", "ANSWER_FEEDBACK_DB")
# 进行中 trace 的可见窗口（秒）：只有 turn.started、尚未写 request_traces 的回合。
RUNNING_TRACE_MAX_AGE_SEC = int(os.getenv("LOG_PANEL_RUNNING_MAX_AGE_SEC", "900") or 900)
# 日志面板 v2：服务端时间窗（分钟）与候选扫描上限（只读、有界）。
LOG_WINDOW_MINUTES = {"all": 0, "15m": 15, "1h": 60, "24h": 1440, "7d": 10080}
LOG_STATUS_VALUES = {"all", "running", "error", "warn", "ok", "slow", "tool_fail"}
LOG_SORT_VALUES = {"newest", "latency", "failures"}
LOG_SWEEP_LIMIT = int(os.getenv("LOG_PANEL_SWEEP_LIMIT", "2000") or 2000)
SLOW_TRACE_MS = 5000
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

_INTENT_CN = {
    "multi_task": "多任务拆解", "dept_members": "按部门查人", "role_members": "按岗位查人",
    "speaker_stats": "群发言统计", "chitchat": "闲聊", "general": "通用问答",
    "knowledge": "知识问答", "image_gen": "图片生成", "image_batch": "批量图片",
    "action": "操作指令", "build": "构建任务", "calendar": "日程",
    "minutes": "会议纪要", "document_qa": "文档问答", "web_search": "联网搜索",
    "code_qa": "代码问答", "contact_info": "联系方式", "executives": "高管查询",
    "group_members": "群成员统计", "group_owner": "群主查询", "top_leader": "最高负责人",
    "leader": "汇报线查询", "relationship": "汇报关系", "self_attribute": "本人属性",
    "person_profile": "人员档案", "unspoken": "未发言统计", "redpacket": "红包统计",
    "whole_org": "全公司统计", "work_chat_export": "工作聊天导出", "leave_query": "请假查询",
    "leave_create": "发起请假", "document_send": "文档发送", "abstain": "弃权/澄清",
}
_STAGE_CN = {
    "admission": "准入检查", "intent": "意图识别", "plan": "计划执行",
    "coverage": "覆盖校验", "compose": "发送答复", "degrade": "降级处理",
}
_PURPOSE_CN = {
    "intent": "意图识别", "tool_choice": "工具选择", "planner": "任务规划",
    "answer": "回答生成", "rewrite": "重写", "taxonomy": "分类解析",
    "vision": "图像理解", "route": "路由判断", "clarify": "澄清生成",
    "rag_rerank": "群消息重排", "intent_warm": "意图前缀预热",
}
_TOOL_CN = {
    "contacts": "通讯录查询", "search_chat": "群消息检索", "search_web": "联网搜索",
    "search_drive": "钉盘搜索", "read_doc": "文档读取", "search_calendar": "日程查询",
    "minutes": "会议纪要", "render_diagram": "图表绘制", "run_calculation": "代码计算",
    "agent_reach": "外部平台读取", "mcp": "高德地图查询", "memory_search": "长期记忆检索",
    "memory_save": "长期记忆保存", "send_dm": "私聊发送", "send_group_message": "群消息发送",
    "trigger_build": "触发构建", "jenkins_log": "构建日志查询", "create_todo": "创建待办",
    "list_approvals": "审批查询", "approval_detail": "审批详情", "handle_approval": "审批处理",
    "submit_leave": "发起请假", "set_reminder": "定时提醒", "reminders": "提醒管理",
    "fetch_url": "网页抓取", "gitlab_search_code": "代码搜索", "gitlab_tree": "仓库目录",
    "gitlab_read_file": "源码读取", "create_calendar_event": "创建日程",
}
_ACTION_CN = {"continue": "继续", "stop": "结束执行", "reply": "直接答复",
              "degrade": "降级处理", "error": "异常"}
_SCOPE_CN = {"org": "组织范围", "group": "群聊范围", "external": "外部信息",
             "self": "本人", "dept": "部门范围"}
_ROUTE_CN = {"planner": "任务规划", "fast_path": "快速路径", "direct": "直接处理",
             "llm": "大模型", "vector": "向量路由", "rule": "规则兜底"}


def _cn(mapping: dict, key: object, default: str = "-") -> str:
    raw = str(key or "").strip()
    if not raw:
        return default
    return mapping.get(raw, raw)


def _fmt_dur(ms: object) -> str:
    try:
        n = int(float(ms or 0))
    except (TypeError, ValueError):
        return "-"
    if n >= 60000:
        minutes, rem = divmod(n, 60000)
        seconds = rem / 1000
        return f"{minutes}分{seconds:.2f}秒"
    if n >= 1000:
        return f"{n / 1000:.2f}秒"
    return f"{n}毫秒"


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
    "reply.verify.started": "回复事实校验开始",
    "reply.verify.completed": "回复事实校验完成",
    "reply.subtask.verified": "子任务回复校验",
    "reply.auto_delivery": "回复自动投递",
    "turn.budget_exhausted": "处理预算耗尽",
    "self_repair.completed": "自我修复",
}

_REPAIR_SELECT_COLUMNS = (
    "ts, trace_id, namespace, status, severity, primary_kind,"
    " failure_kinds, actions, root_cause, advice, model_used, recurrence, summary")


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
        # 可选辅助调用（工具路由/群消息重排）失败已有确定性降级；
        # 被上层取消（cancelled）是我方主动终止等待，都不是模型链路故障。
        if data.get("cancelled"):
            return "warn"
        return "warn" if str(data.get("purpose") or "") in OPTIONAL_MODEL_PURPOSES else "error"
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
    if event == "reply.verify.completed":
        if not data.get("ok", True):
            return "error"
        return "warn" if data.get("issues") else "ok"
    if event == "self_repair.completed":
        severity = str(data.get("severity") or "info")
        if severity == "critical":
            return "error"
        return "warn" if severity == "warning" else "ok"
    if event == "turn.budget_exhausted":
        return "warn"
    if event in ("tool.completed", "stage.completed", "model.called", "turn.completed"):
        return "ok"
    return "info"


def _event_summary(event: str, data: dict) -> str:
    if event == "stage.completed":
        stage = _cn(_STAGE_CN, data.get("stage"))
        action = _cn(_ACTION_CN, data.get("action"))
        extra = data.get("tag") or data.get("reason") or ""
        return f"阶段：{stage} · 动作：{action}" + (f" · {extra}" if extra else "")
    if event == "model.called":
        purpose = _cn(_PURPOSE_CN, data.get("purpose"))
        if not data.get("ok", True):
            detail = str(data.get("error_type") or data.get("error") or "未知错误")
            if data.get("cancelled"):
                return (f"用途：{purpose} · 模型：{data.get('model', '-')} · "
                        f"耗时：{_fmt_dur(data.get('latency_ms'))} · "
                        f"已取消（请求被上层终止，非模型故障）")
            tag = ("（可选辅助环节，已降级）"
                   if str(data.get("purpose") or "") in OPTIONAL_MODEL_PURPOSES else "")
            return (f"用途：{purpose}{tag} · 模型：{data.get('model', '-')} · "
                    f"耗时：{_fmt_dur(data.get('latency_ms'))} · 失败：{detail}")
        return (f"用途：{purpose} · 模型：{data.get('model', '-')} · "
                f"耗时：{_fmt_dur(data.get('latency_ms'))} · "
                f"词元：{data.get('total_tokens', '-')}")
    if event == "intent.decided":
        dec = data.get("decision") if isinstance(data.get("decision"), dict) else {}
        return (f"意图：{_cn(_INTENT_CN, dec.get('intent'))} · "
                f"路由：{_cn(_ROUTE_CN, dec.get('route'))} · "
                f"置信度：{dec.get('confidence', '-')}")
    if event in ("tool.called", "tool.completed", "tool.failed"):
        tool = _cn(_TOOL_CN, data.get("tool"))
        if event == "tool.called":
            return f"工具：{tool} · 开始调用"
        if event == "tool.failed":
            reason = str(data.get("error") or "").strip()
            return (f"工具：{tool} · 耗时：{_fmt_dur(data.get('latency_ms'))} · "
                    + (f"失败原因：{reason}" if reason else "证据无效"))
        ok_text = "证据有效" if data.get("evidence_ok") else "证据无效"
        return f"工具：{tool} · 耗时：{_fmt_dur(data.get('latency_ms'))} · {ok_text}"
    if event == "content.analyzed":
        sem = data.get("semantics") if isinstance(data.get("semantics"), dict) else {}
        return (f"意图：{_cn(_INTENT_CN, sem.get('intent'))} · "
                f"范围：{_cn(_SCOPE_CN, sem.get('scope'))} · "
                f"命令：{sem.get('command') or '无'}")
    if event == "memory.recall":
        return (f"召回记忆 {data.get('atoms', 0)} 条 · "
                f"耗时：{_fmt_dur(data.get('latency_ms'))}")
    if event == "turn.answered":
        q = str(data.get("question") or "")
        return q[:120]
    if event == "turn.completed":
        stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
        return " · ".join(
            f"{_cn(_STAGE_CN, k)} {_fmt_dur(v)}" for k, v in stages.items())
    if event == "turn.started":
        source = {"dingtalk_group": "钉钉群聊", "dingtalk_dm": "钉钉私聊",
                  "proactive": "主动触发"}.get(str(data.get("source") or ""),
                                              data.get("source") or "未知")
        return f"来源：{source} · 问题长度：{data.get('question_len', '-')} 字"
    if event == "trigger.message":
        kind = {"message": "群消息", "recall": "撤回事件",
                "clock": "定时触发"}.get(str(data.get("kind") or ""),
                                       data.get("kind") or "消息")
        return f"来自：{data.get('actor') or '-'} · 类型：{kind}"
    if event == "context.built":
        sources = data.get("sources")
        src = "、".join(str(x) for x in sources) if isinstance(sources, list) else "内部上下文"
        return f"来源：{src} · 长度：{data.get('chars', '-')} 字"
    if event == "reply.verify.started":
        checks = data.get("checks")
        names = "、".join(str(x) for x in checks) if isinstance(checks, list) else "基础校验"
        return (f"校验项目：{names} · 答复长度 {data.get('answer_len', '-')} 字 · "
                f"工具证据 {data.get('observations', 0)} 条")
    if event == "reply.auto_delivery":
        return (f"当前群普通群发已合并进本轮回复（内容 {data.get('content_chars', '-')} 字），"
                "无需二次调用或确认")
    if event == "reply.verify.completed":
        summary = str(data.get("summary") or "")
        issues = data.get("issues") if isinstance(data.get("issues"), list) else []
        msgs = []
        for item in issues[:2]:
            if isinstance(item, dict) and item.get("message"):
                msgs.append(str(item["message"])[:80])
        extra = (" · " + "；".join(msgs)) if msgs else ""
        m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
        quality = ""
        if m:
            quality = (f" · 链接 {m.get('link_count', 0)}"
                       f"（无来源 {m.get('unverified_link_count', 0)}）"
                       f" · 拒答 {'是' if m.get('refusal') else '否'}")
        return (f"结论：{summary} · 用时 {_fmt_dur(data.get('latency_ms'))}"
                f"{quality}{extra}")
    if event == "reply.subtask.verified":
        summary = str(data.get("summary") or "")
        m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
        return (f"子任务 {data.get('index', '-')}/{data.get('total', '-')}："
                f"{summary} · 链接 {m.get('link_count', 0)}"
                f"（无来源 {m.get('unverified_link_count', 0)}）")
    if event == "self_repair.completed":
        kind = _cn(_SELF_REPAIR_KIND_CN, data.get("primary_kind"))
        actions = data.get("actions") if isinstance(data.get("actions"), list) else []
        action_text = "、".join(str(x) for x in actions) or "仅记录"
        return (f"问题：{kind} · 状态：{data.get('status', '-')} · "
                f"动作：{action_text} · {str(data.get('summary') or '')[:100]}")
    if event == "turn.budget_exhausted":
        return f"原因：{data.get('reason') or '处理时间不足'} · 已返回真实部分结果"
    return ""


def _running_trace_items(conn: sqlite3.Connection, limit: int,
                         now: datetime | None = None) -> list[dict]:
    """最近仍在执行（有 turn.started、未写 request_traces）的 trace。"""
    moment = now or datetime.now()
    try:
        rows = conn.execute(
            "select trace_id, ts, payload from journal_events "
            "where event='turn.started' order by id desc limit 40").fetchall()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        tid = str(r["trace_id"] or "").strip()
        if not tid or tid == "-" or tid in seen:
            continue
        seen.add(tid)
        started = _parse_ts(r["ts"])
        if started is None:
            continue
        elapsed_sec = (moment - started).total_seconds()
        if elapsed_sec < 0 or elapsed_sec > RUNNING_TRACE_MAX_AGE_SEC:
            continue
        try:
            if conn.execute("select 1 from request_traces where trace_id = ? limit 1",
                            (tid,)).fetchone():
                continue
            if conn.execute(
                    "select 1 from journal_events where trace_id = ? "
                    "and event='turn.completed' limit 1", (tid,)).fetchone():
                continue
        except sqlite3.Error:
            continue
        sender = ""
        question_len = 0
        try:
            trig = conn.execute(
                "select payload from journal_events where trace_id = ? "
                "and event='trigger.message' order by id desc limit 1",
                (tid,)).fetchone()
            tp = _json_obj(trig["payload"]) if trig else {}
            sender = str(tp.get("actor") or "")
            ev = tp.get("evidence") if isinstance(tp.get("evidence"), dict) else {}
            question_len = int(ev.get("question_len") or 0)
        except Exception:
            pass
        try:
            tp = _json_obj(r["payload"])
            question_len = question_len or int(tp.get("question_len") or 0)
        except Exception:
            pass
        out.append({
            "trace_id": tid,
            "ts": str(r["ts"] or ""),
            "sender": sender,
            "intent": "",
            "latency_ms": max(0, int(elapsed_sec * 1000)),
            "tools": [],
            "tool_failures": 0,
            "error": "",
            "question": (f"（执行中，问题 {question_len} 字）" if question_len
                         else "（执行中…）"),
            "answer_preview": "",
            "status": "running",
            "running": True,
        })
        if len(out) >= max(1, int(limit)):
            break
    return out


def _safe_int(value: object, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return int(value)
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _answers_for_traces(conn: sqlite3.Connection,
                        trace_ids: list[str]) -> dict[str, dict]:
    """批量取每个 trace 最新一条 turn.answered payload（分块避免变量上限）。"""
    out: dict[str, dict] = {}
    ids = [str(t) for t in trace_ids if str(t)]
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"select trace_id, payload from journal_events "
                f"where event='turn.answered' and trace_id in ({marks}) "
                f"order by id desc", chunk).fetchall()
        except sqlite3.Error:
            continue
        for r in rows:
            tid = str(r["trace_id"] or "")
            if tid and tid not in out:
                out[tid] = _json_obj(r["payload"])
    return out


def _model_stats_for_traces(conn: sqlite3.Connection,
                            trace_ids: list[str]) -> dict[str, dict]:
    """批量统计每个 trace 的模型调用次数 / 失败 / Token（只读、有界）。"""
    out: dict[str, dict] = {}
    ids = [str(t) for t in trace_ids if str(t)]
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"select trace_id, payload from journal_events "
                f"where event='model.called' and trace_id in ({marks}) "
                f"order by id asc", chunk).fetchall()
        except sqlite3.Error:
            continue
        for r in rows:
            tid = str(r["trace_id"] or "")
            if not tid:
                continue
            item = out.setdefault(tid, {"model_calls": 0, "model_failures": 0,
                                        "tokens": 0})
            item["model_calls"] += 1
            p = _json_obj(r["payload"])
            # 被上层主动取消（超时/回合结束）不是模型故障；面板事件已按 warn
            # 展示「已取消（非模型故障）」，汇总计数不能把它算进模型失败。
            if not p.get("ok", True) and not p.get("cancelled"):
                item["model_failures"] += 1
            tokens = _safe_int(p.get("total_tokens"), 0)
            if not tokens:
                tokens = (_safe_int(p.get("prompt_tokens"), 0)
                          + _safe_int(p.get("completion_tokens"), 0))
            item["tokens"] += max(0, tokens)
    return out


def _empty_log_page() -> dict:
    return {
        "traces": [], "total": 0, "has_more": False,
        "summary": {
            "total": 0, "running": 0, "ok": 0, "warn": 0, "error": 0,
            "slow": 0, "tool_fail": 0, "success_rate": 0.0, "avg_latency_ms": 0,
            "p95_latency_ms": 0, "tool_calls": 0, "tool_failures": 0,
            "model_calls": 0, "model_failures": 0, "total_tokens": 0,
            "tokens_avg": 0,
        },
        "facets": {"intents": [], "tools": []},
    }


def _p95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(int(v or 0) for v in values)
    import math as _math
    idx = max(0, min(len(ordered) - 1, _math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def _summarize_log_items(items: list[dict]) -> dict:
    finished = [t for t in items if not t.get("running")]
    latencies = [int(t.get("latency_ms") or 0) for t in finished]
    ok = sum(1 for t in finished if t.get("status") == "ok")
    warn = sum(1 for t in finished if t.get("status") == "warn")
    error = sum(1 for t in finished if t.get("status") == "error")
    running = sum(1 for t in items if t.get("running") or t.get("status") == "running")
    slow = sum(1 for t in items
               if t.get("running") or int(t.get("latency_ms") or 0) >= SLOW_TRACE_MS)
    tool_failures = sum(int(t.get("tool_failures") or 0) for t in items)
    tool_fail_traces = sum(1 for t in items if int(t.get("tool_failures") or 0) > 0)
    tool_calls = sum(len(t.get("tools") or []) for t in items)
    model_calls = sum(int(t.get("model_calls") or 0) for t in items)
    model_failures = sum(int(t.get("model_failures") or 0) for t in items)
    total_tokens = sum(int(t.get("tokens") or 0) for t in items)
    return {
        "total": len(items),
        "running": running,
        "ok": ok,
        "warn": warn,
        "error": error,
        "slow": slow,
        "tool_fail": tool_fail_traces,
        "success_rate": round(ok / len(finished), 4) if finished else 0.0,
        "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else 0,
        "p95_latency_ms": _p95(latencies),
        "tool_calls": tool_calls,
        "tool_failures": tool_failures,
        "model_calls": model_calls,
        "model_failures": model_failures,
        "total_tokens": total_tokens,
        "tokens_avg": round(total_tokens / len(finished)) if finished else 0,
    }


def _log_facets(items: list[dict]) -> dict:
    intents: dict[str, int] = {}
    tools: dict[str, int] = {}
    for t in items:
        intent = str(t.get("intent") or "").strip()
        if intent:
            intents[intent] = intents.get(intent, 0) + 1
        for tool in (t.get("tools") or []):
            name = str(tool or "").strip()
            if name:
                tools[name] = tools.get(name, 0) + 1
    return {
        "intents": [
            {"value": k, "label": _cn(_INTENT_CN, k), "count": v}
            for k, v in sorted(intents.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "tools": [
            {"value": k, "label": _cn(_TOOL_CN, k), "count": v}
            for k, v in sorted(tools.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }


def _load_log_page(limit: int = 80, offset: int = 0, query: str = "",
                   status: str = "all", intent: str = "", tool: str = "",
                   window: str = "all", sort: str = "newest") -> dict:
    """trace 浏览器：服务端筛选/排序/分页 + 概览汇总 + facet（只读有界）。"""
    try:
        lim = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        lim = 80
    try:
        off = max(0, int(offset))
    except (TypeError, ValueError):
        off = 0
    status = str(status or "all").strip()
    if status not in LOG_STATUS_VALUES:
        status = "all"
    sort = str(sort or "newest").strip()
    if sort not in LOG_SORT_VALUES:
        sort = "newest"
    window = str(window or "all").strip()
    if window not in LOG_WINDOW_MINUTES:
        window = "all"
    minutes = LOG_WINDOW_MINUTES[window]
    cutoff = datetime.now() - timedelta(minutes=minutes) if minutes else None
    needle = str(query or "").strip().lower()
    intent = str(intent or "").strip()
    tool = str(tool or "").strip()
    if not DB_PATH.exists():
        return _empty_log_page()
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return _empty_log_page()
    try:
        sweep = max(1, int(LOG_SWEEP_LIMIT))
        rows = conn.execute(
            "select trace_id, ts, sender, latency_ms, intent, plan_tools, tools,"
            " tool_failures, write_denied, rate_limited, error "
            "from request_traces order by id desc limit ?", (sweep,)).fetchall()
        running_raw = _running_trace_items(conn, 20)
        row_ids = [str(r["trace_id"] or "") for r in rows]
        run_ids = [str(t.get("trace_id") or "") for t in running_raw]
        all_ids = list(dict.fromkeys(row_ids + run_ids))
        answers = _answers_for_traces(conn, all_ids)
        model_stats = _model_stats_for_traces(conn, all_ids)

        def _keep_ts(ts: str) -> bool:
            if cutoff is None:
                return True
            dt = _parse_ts(ts)
            if dt is None:
                return True
            if dt.tzinfo is not None and cutoff.tzinfo is None:
                dt = dt.replace(tzinfo=None)
            return dt >= cutoff

        raw_items: list[dict] = []
        for item in running_raw:
            if not _keep_ts(str(item.get("ts") or "")):
                continue
            stats = model_stats.get(str(item.get("trace_id") or ""), {})
            item = dict(item)
            item["tokens"] = int(stats.get("tokens") or 0)
            item["model_calls"] = int(stats.get("model_calls") or 0)
            item["model_failures"] = int(stats.get("model_failures") or 0)
            item["answer_preview"] = str(item.get("answer_preview") or "")
            search = (str(item.get("trace_id") or "") + str(item.get("sender") or "")
                      + str(item.get("question") or "")).lower()
            if needle and needle not in search:
                continue
            raw_items.append(item)
        for row in rows:
            tid = str(row["trace_id"] or "")
            ts = str(row["ts"] or "")
            if not _keep_ts(ts):
                continue
            ans = answers.get(tid) or {}
            question = str(ans.get("question") or "")
            answer = str(ans.get("answer") or "")
            search = (tid + question + str(row["intent"] or "") + answer
                      + str(row["sender"] or "")).lower()
            if needle and needle not in search:
                continue
            try:
                tools = json.loads(row["tools"] or "[]")
            except Exception:
                tools = []
            tools = tools if isinstance(tools, list) else []
            warn = bool(row["error"] or row["tool_failures"]
                        or "处理时间已用完" in answer
                        or "模型服务这次异常" in answer
                        or "模型服务账户余额不足" in answer
                        or ans.get("model_error"))
            stats = model_stats.get(tid, {})
            raw_items.append({
                "trace_id": tid,
                "ts": ts,
                "sender": str(row["sender"] or ""),
                "intent": str(row["intent"] or ""),
                "latency_ms": int(row["latency_ms"] or 0),
                "tools": tools,
                "tool_failures": int(row["tool_failures"] or 0),
                "error": str(row["error"] or ""),
                "question": question[:160],
                "answer_preview": answer[:160],
                "status": "error" if row["error"] else ("warn" if warn else "ok"),
                "running": False,
                "tokens": int(stats.get("tokens") or 0),
                "model_calls": int(stats.get("model_calls") or 0),
                "model_failures": int(stats.get("model_failures") or 0),
            })
        facets = _log_facets(raw_items)

        def _pass_status(item: dict) -> bool:
            running = bool(item.get("running") or item.get("status") == "running")
            failures = int(item.get("tool_failures") or 0)
            st = str(item.get("status") or "")
            if status == "all":
                return True
            if status == "running":
                return running
            if status == "tool_fail":
                return failures > 0
            if status == "slow":
                return running or int(item.get("latency_ms") or 0) >= SLOW_TRACE_MS
            if status == "error":
                return st == "error" or st == "warn" or failures > 0
            if status == "warn":
                return st == "warn"
            if status == "ok":
                return st == "ok"
            return True

        filtered = [t for t in raw_items if _pass_status(t)]
        if intent:
            filtered = [t for t in filtered if str(t.get("intent") or "") == intent]
        if tool:
            filtered = [t for t in filtered if tool in (t.get("tools") or [])]
        summary = _summarize_log_items(filtered)
        total = len(filtered)

        running_list = [t for t in filtered if t.get("running") or t.get("status") == "running"]
        finished_list = [t for t in filtered if t not in running_list]
        if sort == "latency":
            finished_list.sort(key=lambda t: (-int(t.get("latency_ms") or 0),
                                              str(t.get("ts") or "")), reverse=False)
        elif sort == "failures":
            finished_list.sort(key=lambda t: (-int(t.get("tool_failures") or 0),
                                              -int(t.get("latency_ms") or 0),
                                              str(t.get("ts") or "")))
        else:
            finished_list.sort(key=lambda t: str(t.get("ts") or ""), reverse=True)
        ordered = running_list + finished_list
        page = ordered[off:off + lim]
        return {
            "traces": page,
            "total": total,
            "has_more": off + len(page) < total,
            "summary": summary,
            "facets": facets,
        }
    except sqlite3.Error:
        return _empty_log_page()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _load_log_traces(limit: int = 80, query: str = "") -> list[dict]:
    """兼容旧调用：返回最近 trace 列表（含进行中 trace / 问题摘要）。"""
    return _load_log_page(limit=limit, query=query)["traces"]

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
    tool_loop = 0
    model_round = 0
    pending_tools: dict[str, list[int]] = {}
    for eid, ts, dt, event, data in parsed:
        if event.startswith("bus."):
            continue  # 事件总线转发是内部镜像，不重复展示
        offset = int((dt - base).total_seconds() * 1000) if (dt and base) else None
        latency = data.get("latency_ms")
        try:
            latency = int(latency) if latency is not None else None
        except (TypeError, ValueError):
            latency = None
        loop_index = None
        model_round_index = None
        title = _EVENT_TITLES.get(event, event)
        tool_name = str(data.get("tool") or "")
        if event == "model.called":
            model_round += 1
            model_round_index = model_round
        elif event == "tool.called":
            tool_loop += 1
            loop_index = tool_loop
            pending_tools.setdefault(tool_name, []).append(loop_index)
            title = f"工具循环 #{loop_index} 开始：{_cn(_TOOL_CN, tool_name)}"
        elif event in ("tool.completed", "tool.failed"):
            queued = pending_tools.get(tool_name) or []
            if queued:
                loop_index = queued.pop(0)
            else:
                tool_loop += 1
                loop_index = tool_loop
            verb = "完成" if event == "tool.completed" else "失败"
            title = f"工具循环 #{loop_index} {verb}：{_cn(_TOOL_CN, tool_name)}"
        events.append({
            "id": eid,
            "ts": ts,
            "offset_ms": offset,
            "event": event,
            "title": title,
            "summary": _event_summary(event, data),
            "status": _event_status(event, data),
            "latency_ms": latency,
            "payload": data,
            "loop_index": loop_index,
            "model_round": model_round_index,
            "tool_name": tool_name,
            "tool_name_cn": _cn(_TOOL_CN, tool_name) if tool_name else "",
        })
    return events


def _build_tool_loops(events: list[dict]) -> list[dict]:
    """把 tool.called 与 tool.completed/failed 配成「工具循环」条目，供前端展示循环链路。"""
    loops: dict[int, dict] = {}
    for ev in events:
        idx = ev.get("loop_index")
        if not idx:
            continue
        item = loops.setdefault(int(idx), {
            "index": int(idx),
            "tool": ev.get("tool_name") or "",
            "tool_cn": ev.get("tool_name_cn") or "",
            "started_ts": "",
            "ended_ts": "",
            "started_offset_ms": None,
            "ended_offset_ms": None,
            "latency_ms": None,
            "status": "running",
            "evidence_ok": None,
            "model_round": None,
            "args": {},
            "result_preview": "",
            "failure_kind": "",
            "failure_reason": "",
            "suggestion": "",
            "budget_limited": False,
            "timeout_s": None,
        })
        payload = ev.get("payload") or {}
        if ev["event"] == "tool.called":
            item["tool"] = ev.get("tool_name") or item["tool"]
            item["tool_cn"] = ev.get("tool_name_cn") or item["tool_cn"]
            item["started_ts"] = ev.get("ts") or ""
            item["started_offset_ms"] = ev.get("offset_ms")
            if isinstance(payload.get("args"), dict):
                item["args"] = payload["args"]
        elif ev["event"] in ("tool.completed", "tool.failed"):
            item["ended_ts"] = ev.get("ts") or ""
            item["ended_offset_ms"] = ev.get("offset_ms")
            item["latency_ms"] = ev.get("latency_ms")
            item["status"] = "ok" if ev["event"] == "tool.completed" else "error"
            item["evidence_ok"] = payload.get("evidence_ok")
            if isinstance(payload.get("args"), dict) and payload["args"]:
                item["args"] = payload["args"]
            if payload.get("result_preview"):
                item["result_preview"] = str(payload["result_preview"])[:240]
            if ev["event"] == "tool.failed":
                item["failure_kind"] = str(payload.get("failure_kind") or "")
                item["failure_reason"] = str(payload.get("error") or "")
                item["suggestion"] = str(payload.get("suggestion") or "")
                item["budget_limited"] = bool(payload.get("budget_limited"))
                try:
                    item["timeout_s"] = (float(payload["timeout_s"])
                                         if payload.get("timeout_s") is not None else None)
                except (TypeError, ValueError):
                    item["timeout_s"] = None
    # 把每次工具循环前最近一次模型调用轮次标出来，前端可展示「模型→工具」循环
    ordered = sorted(loops.values(), key=lambda x: x["index"])
    for item in ordered:
        last_model = None
        for ev in events:
            if ev["event"] == "model.called" and ev.get("model_round"):
                if ev.get("offset_ms") is not None and item["started_offset_ms"] is not None \
                        and ev["offset_ms"] <= item["started_offset_ms"]:
                    last_model = ev["model_round"]
        item["model_round"] = last_model
    return ordered


_CONSOLE_TOOL_RE = re.compile(r"^\[TOOL\]\s+([A-Za-z0-9_]+)\s+->\s*(.*)", re.S)


def _enrich_loops_from_console(loops: list[dict], console_rows: list) -> list[dict]:
    """老日志的 tool.failed 没写失败原因：从控制台 `[TOOL] 工具 -> 结果` 行补齐。

    新日志已经直接落 failure_kind/error/suggestion/args；这里兜底历史 trace，
    让面板同样能回答「为什么失败、失败了怎么办」。
    """
    entries: list[tuple[datetime | None, str, str]] = []
    for row in console_rows:
        line = str(row["line"] or "")
        m = _CONSOLE_TOOL_RE.match(line)
        if not m:
            continue
        entries.append((_parse_ts(row["ts"]), m.group(1), m.group(2).strip()))
    for loop in loops:
        if loop.get("failure_reason") or loop.get("result_preview"):
            continue
        end_dt = _parse_ts(loop.get("ended_ts"))
        tool = str(loop.get("tool") or "")
        best, delta = "", 999.0
        for ts, t_name, msg in entries:
            if t_name != tool:
                continue
            d = abs((ts - end_dt).total_seconds()) if (ts and end_dt) else 999.0
            if d <= 3.0 and d < delta:
                best, delta = msg, d
        if not best:
            continue
        if loop.get("status") == "error":
            loop["failure_reason"] = best
            if "超时" in best:
                loop["failure_kind"] = "timeout"
                m = re.search(r"超过\s*([\d.]+)\s*秒", best) or re.search(r">([\d.]+)s", best)
                sec = round(float(m.group(1)), 2) if m else None
                loop["timeout_s"] = sec
                loop["budget_limited"] = bool(sec is not None and sec < 90)
                loop["failure_reason"] = (
                    f"工具调用超时：接口在 {sec:.2f} 秒内没有返回，"
                    "当时子任务剩余预算不足被截断"
                    if sec is not None else "工具调用超时：接口未在预算内返回")
                loop["suggestion"] = (
                    "已把多任务子任务预算从 75 秒提升到 150 秒；若仍超时请稍后重试，"
                    "或缩小查询范围 / 改用更具体的部门路径")
            else:
                loop["failure_kind"] = "failed"
                loop["suggestion"] = "检查工具权限、参数或上游接口后重试"
        else:
            loop["result_preview"] = " ".join(best.split())[:240]
    return loops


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
            add("warn", f"阶段「{_cn(_STAGE_CN, name)}」耗时 {_fmt_dur(ms)}",
                "该阶段超过 5 秒，是本次总耗时的主要来源")
    for ev in events:
        if ev["event"] == "model.called" and not ev["payload"].get("ok", True):
            payload = ev["payload"]
            purpose = str(payload.get("purpose") or "")
            purpose_cn = _cn(_PURPOSE_CN, purpose)
            detail = str(payload.get("error_type") or payload.get("error") or "未知错误")
            if payload.get("cancelled"):
                add("warn", f"模型调用已取消（{purpose_cn}）",
                    f"{detail}；请求被上层终止（非模型故障），不影响已获得的工具证据")
            elif purpose in OPTIONAL_MODEL_PURPOSES:
                fallback = ("已保留全量工具继续执行" if purpose == "tool_choice"
                            else "已退回字面排序继续检索")
                add("warn", f"可选辅助模型调用失败（{purpose_cn}）",
                    f"{detail}；{fallback}，不影响本轮证据与答复")
            else:
                add("error", f"模型调用失败（{purpose_cn}）",
                    "请检查模型服务连接、限流或余额状态")
        if ev["event"] == "stage.completed" and ev["payload"].get("error_type"):
            add("error", f"阶段异常（{_cn(_STAGE_CN, ev['payload'].get('stage'))}）",
                str(ev["payload"].get("error_type")))
    loops = meta.get("tool_loops") if isinstance(meta.get("tool_loops"), list) else []
    failed_loops = [x for x in loops if x.get("status") == "error"]
    if failed_loops:
        for loop in failed_loops[:4]:
            reason = loop.get("failure_reason") or "工具返回失败"
            suggestion = loop.get("suggestion") or "检查工具权限/参数/上游接口后重试"
            add("error", f"工具调用失败：{loop.get('tool_cn') or loop.get('tool') or '工具'}"
                         f"（第 {loop.get('index')} 轮）",
                f"失败原因：{reason}；处理建议：{suggestion}")
    elif meta.get("tool_failures"):
        failed_tools = [e.get("tool_name_cn") or e.get("tool")
                        for e in events if e["event"] == "tool.failed"]
        names = "、".join(dict.fromkeys(x for x in failed_tools if x))
        add("error", f"工具失败 {meta.get('tool_failures')} 次" + (f"（{names}）" if names else ""),
            "失败的工具结果不算证据、不缓存；检查工具权限/参数/上游接口")
    if meta.get("error"):
        add("error", "链路错误", str(meta.get("error")))
    if "处理时间已用完" in (answer or ""):
        budget_note = ("其中工具因剩余预算不足被提前截断：已提升多任务子任务预算至 150 秒，"
                       "并增加失败原因分类与兜底答复"
                       if any(x.get("budget_limited") for x in loops) else
                       "智能体在剩余预算不足 5 秒时停止")
        add("warn", "触发处理时间上限",
            f"{budget_note}；已返回「处理时间已用完」")
    for ev in events:
        if ev["event"] != "reply.verify.completed":
            continue
        payload = ev.get("payload") or {}
        issues = payload.get("issues") if isinstance(payload.get("issues"), list) else []
        detail = "；".join(str(i.get("message") or "") for i in issues[:3] if isinstance(i, dict))
        if not payload.get("ok", True):
            add("error", "回复质检拦截：答复未通过校验",
                (detail or str(payload.get("summary") or "已改为安全说明")))
        elif issues:
            add("warn", "回复质检修正：" + str(payload.get("summary") or ""), detail)
    if "模型服务这次异常" in (answer or "") or "模型服务账户余额不足" in (answer or ""):
        add("error", "模型链路异常", "答复里包含模型异常/余额不足说明，请检查模型服务")
    if meta.get("rate_limited"):
        add("warn", "本轮触发模型限流", "429 冷却期间走降级答复")
    repair = meta.get("self_repair") if isinstance(meta.get("self_repair"), dict) else {}
    if repair:
        severity = str(repair.get("severity") or "info")
        level = "error" if severity == "critical" else ("warn" if severity == "warning" else "ok")
        actions = repair.get("actions") if isinstance(repair.get("actions"), list) else []
        add(level,
            f"自我修复：{_cn(_SELF_REPAIR_KIND_CN, repair.get('primary_kind'))}"
            f"（{repair.get('status', '-')}）",
            f"根因：{repair.get('root_cause') or '-'}；动作：{'、'.join(str(a) for a in actions) or '仅记录'}")
    if not notes:
        add("ok", "未发现明显异常", "所有阶段与工具调用均在阈值内")
    return notes


def _model_calls(events: list[dict]) -> list[dict]:
    """把 model.called 事件整理成结构化调用表（用途/耗时/Token/错误/可选降级）。"""
    out: list[dict] = []
    for ev in events:
        if ev.get("event") != "model.called":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        purpose = str(payload.get("purpose") or "")
        prompt_tokens = max(0, _safe_int(payload.get("prompt_tokens"), 0))
        completion_tokens = max(0, _safe_int(payload.get("completion_tokens"), 0))
        total_tokens = _safe_int(payload.get("total_tokens"), 0)
        if total_tokens <= 0:
            total_tokens = prompt_tokens + completion_tokens
        idx = len(out) + 1
        latency = ev.get("latency_ms")
        if latency is None:
            latency = payload.get("latency_ms")
        out.append({
            "index": idx,
            "model_round": ev.get("model_round") or idx,
            "ts": str(ev.get("ts") or ""),
            "offset_ms": ev.get("offset_ms"),
            "purpose": purpose,
            "purpose_cn": _cn(_PURPOSE_CN, purpose),
            "model": str(payload.get("model") or ""),
            "latency_ms": (max(0, _safe_int(latency, 0))
                           if latency is not None else None),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": max(0, total_tokens),
            "ok": bool(payload.get("ok", True)),
            "optional": purpose in OPTIONAL_MODEL_PURPOSES,
            "cancelled": bool(payload.get("cancelled")),
            "error_type": str(payload.get("error_type") or ""),
            "error": str(payload.get("error") or ""),
        })
    return out


def _stage_breakdown(stages: object) -> list[dict]:
    """阶段耗时占比（按耗时降序；无阶段记录返回空数组）。"""
    items: list[dict] = []
    total = 0
    if isinstance(stages, dict):
        for key, value in stages.items():
            ms = max(0, _safe_int(value, 0))
            items.append({"stage": str(key), "name": _cn(_STAGE_CN, key), "ms": ms})
            total += ms
    for item in items:
        item["percent"] = round(item["ms"] * 100.0 / total, 1) if total > 0 else 0.0
    items.sort(key=lambda x: (-x["ms"], x["stage"]))
    return items


def _model_totals(calls: list[dict]) -> dict:
    tokens = sum(int(c.get("total_tokens") or 0) for c in calls)
    latency = sum(int(c.get("latency_ms") or 0) for c in calls
                  if c.get("latency_ms") is not None)
    failures = sum(1 for c in calls
                   if not c.get("ok") and not c.get("cancelled"))
    return {"total_tokens": tokens, "model_ms": latency, "model_failures": failures}


def _load_running_trace_detail(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """进行中 trace 的实时详情：只有 journal_events，request_traces 尚未落库。"""
    events = _trace_events(conn, trace_id)
    if not events:
        return None
    now = datetime.now()
    start_ts = str(events[0]["ts"] or "")
    start_dt = _parse_ts(start_ts)
    elapsed_ms = (max(0, int((now - start_dt).total_seconds() * 1000))
                  if start_dt else 0)
    sender = ""
    intent = ""
    tools: list[str] = []
    for ev in events:
        payload = ev.get("payload") or {}
        if ev["event"] == "trigger.message" and not sender:
            sender = str(payload.get("actor") or "")
        elif ev["event"] == "intent.decided" and not intent:
            decision = payload.get("decision") if isinstance(payload.get("decision"), dict) else {}
            intent = str(decision.get("intent") or payload.get("intent") or "")
        elif ev["event"] == "tool.called":
            name = str(ev.get("tool_name") or "")
            if name:
                tools.append(name)
    if start_dt:
        lo = start_dt.isoformat(timespec="milliseconds")
        hi = (now + timedelta(seconds=2)).isoformat(timespec="milliseconds")
    else:
        lo, hi = start_ts, start_ts[:19] + ".999"
    try:
        console_rows = conn.execute(
            "select ts, line from console_logs where ts >= ? and ts <= ? "
            "order by id asc limit 400", (lo, hi)).fetchall()
    except sqlite3.Error:
        console_rows = []
    console = [str(r["line"] or "") for r in console_rows]
    model_events = [e for e in events if e["event"] == "model.called"]
    tool_starts = [e for e in events if e["event"] == "tool.called"]
    tool_loops = _enrich_loops_from_console(_build_tool_loops(events), console_rows)
    tool_latencies = [
        (e["latency_ms"], e.get("tool_name_cn") or e.get("tool_name") or "")
        for e in events
        if e["event"] in ("tool.completed", "tool.failed")
        and e["latency_ms"] is not None]
    slowest, slowest_tool = (max(tool_latencies, key=lambda x: x[0])
                             if tool_latencies else (0, ""))
    purpose_counts: dict[str, int] = {}
    for ev in model_events:
        purpose = _cn(_PURPOSE_CN, (ev.get("payload") or {}).get("purpose"))
        purpose_counts[purpose] = purpose_counts.get(purpose, 0) + 1
    tool_failures = sum(1 for e in events if e["event"] == "tool.failed")
    stats = {
        "total_ms": elapsed_ms,
        "model_rounds": len(model_events),
        "model_purpose_counts": purpose_counts,
        "tool_calls": len(tool_starts),
        "tool_loops": len(tool_loops),
        "tool_failures": tool_failures,
        "slowest_tool_ms": slowest,
        "slowest_tool_name": slowest_tool,
        "events": len(events),
    }
    stages: dict[str, int] = {}
    for ev in events:
        if ev["event"] != "stage.completed":
            continue
        p = ev.get("payload") or {}
        if p.get("stage"):
            stages[str(p["stage"])] = int(p.get("latency_ms") or 0)
    model_calls = _model_calls(events)
    stats.update(_model_totals(model_calls))
    stage_breakdown = _stage_breakdown(stages)
    meta = {
        "trace_id": trace_id,
        "ts": start_ts,
        "sender": sender,
        "intent": intent,
        "intent_cn": _cn(_INTENT_CN, intent),
        "latency_ms": elapsed_ms,
        "tools": tools,
        "plan_tools": [],
        "tool_failures": tool_failures,
        "write_denied": 0,
        "rate_limited": 0,
        "error": "",
        "stages": stages,
        "question": "",
        "answer": "",
        "model_error": "",
        "tool_loops": tool_loops,
        "self_repair": {},
        "running": True,
    }
    diagnosis = _diagnose_trace(meta, stats, events, "")
    diagnosis.insert(0, {
        "level": "ok",
        "title": "执行进行中",
        "detail": f"已运行 {_fmt_dur(elapsed_ms)}，日志事件实时追加中，完成后自动刷新为完整结果",
    })
    return {
        "meta": meta,
        "stats": stats,
        "diagnosis": diagnosis,
        "tool_loops": tool_loops,
        "events": events,
        "console": console,
        "self_repair": {},
        "model_calls": model_calls,
        "stages": stage_breakdown,
        "running": True,
    }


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
            return _load_running_trace_detail(conn, trace_id)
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
        repair_row = conn.execute(
            "select payload from journal_events where trace_id = ? "
            "and event='self_repair.completed' order by id desc limit 1",
            (trace_id,)).fetchone()
        self_repair = _json_obj(repair_row["payload"]) if repair_row else {}
        repair_ledger = _load_repair_record(trace_id)
        if repair_ledger:
            for key in ("ts", "trace_id", "namespace", "status", "severity",
                        "primary_kind", "failure_kinds", "actions", "root_cause",
                        "advice", "model_used", "recurrence", "summary"):
                if key in repair_ledger:
                    self_repair[key] = repair_ledger[key]
        if self_repair:
            _with_repair_labels(self_repair)
        # 控制台日志的 [TOOL] 行不带 trace= 前缀：按本 trace 的时间窗取，才能拿到
        # 工具入参/返回摘要/失败原因（老日志只有控制台记录了超时原因）。
        start_ts = str(events[0]["ts"]) if events else str(row["ts"] or "")
        end_ts = str(events[-1]["ts"]) if events else start_ts
        start_dt, end_dt = _parse_ts(start_ts), _parse_ts(end_ts)
        if start_dt and end_dt:
            lo = start_dt.isoformat(timespec="milliseconds")
            hi = (end_dt + timedelta(seconds=2)).isoformat(timespec="milliseconds")
        else:
            lo, hi = start_ts, end_ts[:19] + ".999"
        console_rows = conn.execute(
            "select ts, line from console_logs where ts >= ? and ts <= ? "
            "order by id asc limit 400", (lo, hi)).fetchall()
        console = [str(r["line"] or "") for r in console_rows]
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
        tool_loops = _enrich_loops_from_console(_build_tool_loops(events), console_rows)
        tool_latencies = [(e["latency_ms"], e.get("tool_name_cn") or e.get("tool_name") or "")
                          for e in events
                          if e["event"] in ("tool.completed", "tool.failed")
                          and e["latency_ms"] is not None]
        slowest, slowest_tool = max(tool_latencies, key=lambda x: x[0]) if tool_latencies else (0, "")
        purpose_counts: dict[str, int] = {}
        for ev in model_events:
            purpose = _cn(_PURPOSE_CN, (ev.get("payload") or {}).get("purpose"))
            purpose_counts[purpose] = purpose_counts.get(purpose, 0) + 1
        stats = {
            "total_ms": int(row["latency_ms"] or 0),
            "model_rounds": len(model_events),
            "model_purpose_counts": purpose_counts,
            "tool_calls": len(tool_starts) or len(tools),
            "tool_loops": len(tool_loops),
            "tool_failures": int(row["tool_failures"] or 0),
            "slowest_tool_ms": slowest,
            "slowest_tool_name": slowest_tool,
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
        model_calls = _model_calls(events)
        stats.update(_model_totals(model_calls))
        stage_breakdown = _stage_breakdown(stages)
        meta = {
            "trace_id": str(row["trace_id"] or ""),
            "ts": str(row["ts"] or ""),
            "sender": str(row["sender"] or ""),
            "intent": str(row["intent"] or ""),
            "intent_cn": _cn(_INTENT_CN, row["intent"]),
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
            "tool_loops": tool_loops,
            "self_repair": self_repair,
            "running": False,
        }
        return {
            "meta": meta,
            "stats": stats,
            "diagnosis": _diagnose_trace(meta, stats, events, meta["answer"]),
            "tool_loops": tool_loops,
            "events": events,
            "console": console,
            "self_repair": self_repair,
            "model_calls": model_calls,
            "stages": stage_breakdown,
            "running": False,
        }
    finally:
        conn.close()


def _compare_side(detail: dict) -> dict:
    meta = detail.get("meta") or {}
    stats = detail.get("stats") or {}
    loops = detail.get("tool_loops") or []
    diagnosis = detail.get("diagnosis") or []
    status = "running" if (detail.get("running") or meta.get("running")) else (
        "error" if (meta.get("error") or stats.get("tool_failures"))
        else ("warn" if any(d.get("level") == "warn" for d in diagnosis) else "ok"))
    tools = meta.get("tools") if isinstance(meta.get("tools"), list) else []
    tools = [str(t) for t in tools if str(t)]
    if not tools:
        tools = [str(x.get("tool") or "") for x in loops if x.get("tool")]
    tools = list(dict.fromkeys(tools))
    stages_map = meta.get("stages") if isinstance(meta.get("stages"), dict) else {}
    return {
        "trace_id": str(meta.get("trace_id") or ""),
        "ts": str(meta.get("ts") or ""),
        "sender": str(meta.get("sender") or ""),
        "intent": str(meta.get("intent") or ""),
        "intent_cn": str(meta.get("intent_cn")
                        or _cn(_INTENT_CN, meta.get("intent"))),
        "status": status,
        "latency_ms": int(stats.get("total_ms") or meta.get("latency_ms") or 0),
        "total_tokens": int(stats.get("total_tokens") or 0),
        "model_rounds": int(stats.get("model_rounds") or 0),
        "model_calls": len(detail.get("model_calls") or []),
        "model_failures": int(stats.get("model_failures") or 0),
        "tool_calls": int(stats.get("tool_calls") or 0),
        "tool_failures": int(stats.get("tool_failures") or 0),
        "slowest_tool_ms": int(stats.get("slowest_tool_ms") or 0),
        "slowest_tool_name": str(stats.get("slowest_tool_name") or ""),
        "stages": {str(k): max(0, _safe_int(v, 0))
                   for k, v in stages_map.items()},
        "stages_breakdown": detail.get("stages") or [],
        "tools": tools,
        "diagnosis": [
            {"level": str(d.get("level") or ""), "title": str(d.get("title") or ""),
             "detail": str(d.get("detail") or "")} for d in diagnosis
        ],
    }


def _compare_traces(base_id: str, candidate_id: str) -> dict | None:
    """只读对比两条 trace：指标差、阶段差、工具/诊断变化。"""
    base_detail = _load_trace_detail(base_id)
    cand_detail = _load_trace_detail(candidate_id)
    if base_detail is None or cand_detail is None:
        return None
    base = _compare_side(base_detail)
    cand = _compare_side(cand_detail)
    stage_keys = list(dict.fromkeys(list(base["stages"].keys())
                                    + list(cand["stages"].keys())))
    stages = []
    for key in stage_keys:
        b = int(base["stages"].get(key) or 0)
        c = int(cand["stages"].get(key) or 0)
        stages.append({
            "stage": key,
            "name": _cn(_STAGE_CN, key),
            "base_ms": b, "candidate_ms": c, "delta_ms": c - b,
        })
    stages.sort(key=lambda x: (-max(x["base_ms"], x["candidate_ms"]), x["stage"]))
    base_titles = {d["title"] for d in base["diagnosis"]}
    cand_titles = {d["title"] for d in cand["diagnosis"]}
    deltas = {
        "latency_ms": cand["latency_ms"] - base["latency_ms"],
        "total_tokens": cand["total_tokens"] - base["total_tokens"],
        "model_rounds": cand["model_rounds"] - base["model_rounds"],
        "model_failures": cand["model_failures"] - base["model_failures"],
        "tool_calls": cand["tool_calls"] - base["tool_calls"],
        "tool_failures": cand["tool_failures"] - base["tool_failures"],
        "slowest_tool_ms": cand["slowest_tool_ms"] - base["slowest_tool_ms"],
        "stages": stages,
        "tools_added": sorted(set(cand["tools"]) - set(base["tools"])),
        "tools_removed": sorted(set(base["tools"]) - set(cand["tools"])),
        "diagnosis_added": sorted(cand_titles - base_titles),
        "diagnosis_removed": sorted(base_titles - cand_titles),
    }
    return {"base": base, "candidate": cand, "deltas": deltas}


async def logs_page(_: web.Request) -> web.Response:
    return web.Response(text=LOG_PANEL_FILE.read_text(encoding="utf-8"),
                        content_type="text/html")


async def api_log_traces(request: web.Request) -> web.Response:
    q = request.query

    def _qint(name: str, default: int) -> int:
        try:
            return int(str(q.get(name, default)))
        except (TypeError, ValueError):
            return default

    page = await asyncio.to_thread(
        _load_log_page,
        limit=_qint("limit", 80), offset=_qint("offset", 0),
        query=str(q.get("q") or ""),
        status=str(q.get("status") or "all"),
        intent=str(q.get("intent") or ""),
        tool=str(q.get("tool") or ""),
        window=str(q.get("window") or "all"),
        sort=str(q.get("sort") or "newest"))
    return web.Response(text=json.dumps(page, ensure_ascii=False),
                        content_type="application/json")


async def api_log_compare(request: web.Request) -> web.Response:
    base = str(request.query.get("base") or "").strip()
    candidate = str(request.query.get("candidate") or "").strip()
    if not base or not candidate:
        return web.Response(
            text=json.dumps({"error": "missing_params", "base": base,
                             "candidate": candidate}, ensure_ascii=False),
            content_type="application/json", status=400)
    result = await asyncio.to_thread(_compare_traces, base, candidate)
    if result is None:
        return web.Response(
            text=json.dumps({"error": "trace_not_found", "base": base,
                             "candidate": candidate}, ensure_ascii=False),
            content_type="application/json", status=404)
    return web.Response(text=json.dumps(result, ensure_ascii=False),
                        content_type="application/json")


async def api_log_trace(request: web.Request) -> web.Response:
    trace_id = str(request.match_info.get("trace_id") or "").strip()
    detail = await asyncio.to_thread(_load_trace_detail, trace_id)
    if detail is None:
        return web.Response(
            text=json.dumps({"error": "trace_not_found", "trace_id": trace_id},
                            ensure_ascii=False),
            content_type="application/json", status=404)
    return web.Response(text=json.dumps(detail, ensure_ascii=False),
                        content_type="application/json")


def _load_log_revision(trace_id: str = "") -> dict:
    """日志库轻量版本号：任一表有新行就变化，SSE 用它触发前端增量刷新。"""
    if not DB_PATH.exists():
        return {"traces": 0, "journal": 0, "console": 0}
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return {"traces": 0, "journal": 0, "console": 0}
    try:
        def _max(table: str) -> int:
            try:
                row = conn.execute(
                    f"select coalesce(max(id), 0) from {table}").fetchone()
                return int(row[0] or 0) if row else 0
            except sqlite3.Error:
                return 0
        return {"traces": _max("request_traces"),
                "journal": _max("journal_events"),
                "console": _max("console_logs")}
    finally:
        conn.close()


async def api_log_stream(request: web.Request) -> web.StreamResponse:
    """SSE 实时推送：日志库有新行（trace/事件/控制台）就在 1 秒内唤醒前端刷新。"""
    trace_id = str(request.query.get("trace") or "").strip()
    resp = web.StreamResponse(status=200, reason="OK", headers={
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    })
    await resp.prepare(request)
    last_key = None
    last_ping = time.monotonic()
    try:
        while True:
            rev = await asyncio.to_thread(_load_log_revision, trace_id)
            key = (rev["traces"], rev["journal"], rev["console"])
            if key != last_key:
                last_key = key
                payload = json.dumps(rev, ensure_ascii=False)
                await resp.write(
                    f"event: logs-update\ndata: {payload}\n\n".encode("utf-8"))
            now = time.monotonic()
            if now - last_ping >= 15:
                last_ping = now
                await resp.write(b": ping\n\n")
            if request.transport is None:
                break
            await asyncio.sleep(0.6)
    except (asyncio.CancelledError, ConnectionResetError, OSError):
        pass
    return resp


def _repair_item(row: sqlite3.Row) -> dict:
    item = {key: row[key] for key in _REPAIR_SELECT_COLUMNS.split(", ")}
    item["failure_kinds"] = _json_list(item.get("failure_kinds"))
    item["actions"] = _json_list(item.get("actions"))
    item["model_used"] = bool(item.get("model_used"))
    item["recurrence"] = int(item.get("recurrence") or 0)
    for key in ("ts", "trace_id", "namespace", "status", "severity",
                "primary_kind", "root_cause", "advice", "summary"):
        item[key] = str(item.get(key) or "")
    return _with_repair_labels(item)


def _with_repair_labels(item: dict) -> dict:
    """面板展示标签由 self_repair.KIND_LABELS 唯一提供，前后端不再各维护一份。"""
    item["primary_kind_cn"] = _cn(_SELF_REPAIR_KIND_CN, item.get("primary_kind"))
    kinds = item.get("failure_kinds") if isinstance(item.get("failure_kinds"), list) else []
    item["failure_kinds_cn"] = [_cn(_SELF_REPAIR_KIND_CN, k) for k in kinds]
    return item


def _load_repair_record(trace_id: str) -> dict:
    """只读 self_repair.sqlite：补齐旧事件的 root_cause/advice 等台账字段。"""
    path = state_path("self_repair.sqlite", "SELF_REPAIR_DB")
    if not path.exists() or not str(trace_id or "").strip():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return {}
    try:
        row = conn.execute(
            f"select {_REPAIR_SELECT_COLUMNS} from repairs where trace_id = ? limit 1",
            (str(trace_id),)).fetchone()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return _repair_item(row) if row is not None else {}


def _load_self_repairs(limit: int = 50) -> list[dict]:
    """只读 self_repair.sqlite 的最近修复记录（库不存在返回空）。"""
    path = state_path("self_repair.sqlite", "SELF_REPAIR_DB")
    if not path.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            f"select {_REPAIR_SELECT_COLUMNS} from repairs order by id desc limit ?",
            (max(1, min(500, int(limit))),)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [_repair_item(r) for r in rows]


def _json_list(raw: object) -> list:
    try:
        data = json.loads(str(raw or "[]"))
    except Exception:
        return []
    return data if isinstance(data, list) else []


async def api_self_repair(request: web.Request) -> web.Response:
    limit = request.query.get("limit", "50")
    try:
        limit = int(limit)
    except ValueError:
        limit = 50
    return web.Response(
        text=json.dumps({"repairs": _load_self_repairs(limit)}, ensure_ascii=False),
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
    app.router.add_get("/api/logs/compare", api_log_compare)
    app.router.add_get("/api/logs/stream", api_log_stream)
    app.router.add_get("/api/self-repair", api_self_repair)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
