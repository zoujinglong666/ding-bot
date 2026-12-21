# -*- coding: utf-8 -*-
"""管理员工作聊天记录导出。

边界：
- DWS 只负责按发送者 + 时间范围读取消息（私聊 + 群聊）；
- 大模型只负责判断每条消息是否属于工作记录，输出结构化 JSON；
- 代码只做时间/分页/去重/格式，不用工作关键词猜语义；
- 结果只在本轮内存中组装，不写长期库。
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.integrations.dws_client import _pick, run_dws_json

TZ = ZoneInfo("Asia/Shanghai")
MAX_RANGE_DAYS = 31      # 单个拉取窗口上限（dws 单次查询能力边界）
MAX_TOTAL_DAYS = 183     # 总范围上限：循环分段后最多支持近半年
MAX_MESSAGES = 1500
BATCH_SIZE = 20
JUDGE_TIMEOUT = 60.0
# 本功能只导出「下班后」的记录：18:30 是功能定义，不是每次请求可选参数。
EVENING_HOUR = 18
EVENING_MINUTE = 30

JUDGE_SYSTEM = """<role>你是工作聊天记录判定器。只判断消息是否属于工作沟通，不做总结、不编造。</role>
<rules>
- 工作记录：项目、任务、需求、代码、测试、发布、客户、合同、审批、会议、排期、绩效、行政事务等与工作职责相关的沟通。
- 非工作：纯私人生活、寒暄、表情、红包、广告、无关闲聊、系统通知、机器人自动消息。
- 短句如「好的/收到/可以」要结合 prev 判断；prev 是同一会话的前一条消息。
- 每条都要给 confidence，拿不准时低置信，不要强行归为工作。
- 只输出 JSON，不要解释文字和代码块。
</rules>
<output_format>
{"results":[{"index":1,"is_work":true,"category":"项目|任务|客户|审批|会议|代码|行政|其他","reason":"不超过30字","confidence":0.0}]}
results 必须覆盖输入里的每个 index，不得漏项。
</output_format>"""


@dataclass(frozen=True)
class WorkMessage:
    index: int
    message_id: str
    ts: str
    sender: str
    conversation: str
    text: str
    prev: str = ""
    is_work: bool | None = None
    category: str = ""
    reason: str = ""
    confidence: float = 0.0


def _parse_time(value: str) -> datetime:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("时间不能为空")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"时间格式不支持：{raw}") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def _dws_time(dt: datetime) -> str:
    """+search-msg 的时间边界要求 RFC3339（带时区），不是空格格式。"""
    return dt.astimezone(TZ).isoformat(timespec="seconds")


def _messages_from_payload(payload) -> list[dict]:
    if isinstance(payload, list):
        return [m for m in payload if isinstance(m, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("messages", "items", "list"):
        value = payload.get(key)
        if isinstance(value, list):
            return [m for m in value if isinstance(m, dict)]
    inner = payload.get("data")
    if inner is not None and inner is not payload:
        return _messages_from_payload(inner)
    return []


def _is_complete(payload) -> bool:
    if not isinstance(payload, dict):
        return True
    if payload.get("complete") is False:
        return False
    if payload.get("hasMore") or payload.get("truncated"):
        return False
    inner = payload.get("data")
    if isinstance(inner, dict) and inner.get("complete") is False:
        return False
    meta = payload.get("meta")
    if isinstance(meta, dict):
        pagination = meta.get("pagination")
        if isinstance(pagination, dict) and (
                pagination.get("hasMore") or pagination.get("next_token")):
            return False
    return True


def _msg_text(msg: dict) -> str:
    return str(_pick(msg, "text", "content", "contentText", "body") or "").strip()


def _msg_sender(msg: dict) -> str:
    return str(_pick(msg, "senderName", "senderNick", "sender", "senderId") or "").strip()


def _msg_conversation(msg: dict) -> str:
    return str(_pick(msg, "conversationTitle", "conversationName", "chatName",
                     "groupName", "conversationId", "openConversationId", "cid") or "").strip()


def _msg_id(msg: dict) -> str:
    return str(_pick(msg, "messageId", "message_id", "openMessageId", "id") or "").strip()


def _msg_ts(msg: dict) -> str:
    return str(_pick(msg, "createdAt", "createTime", "sendTime", "time", "ts") or "")[:19]


def _truncate(text: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def _parse_ts(value: str) -> datetime | None:
    try:
        return _parse_time(value)
    except (ValueError, TypeError):
        return None


async def _conversation_names(start_dt: datetime, end_dt: datetime) -> dict[str, str]:
    """同一时间窗的会话名称；失败只回空表，不影响正文。"""
    try:
        data = await run_dws_json([
            "chat", "+recent-conversations",
            "--start", _dws_time(start_dt), "--end", _dws_time(end_dt),
            "-f", "json",
        ], timeout=60)
    except Exception:
        return {}
    convs = ((data or {}).get("data") or {}).get("conversations") \
        if isinstance(data, dict) else None
    if not isinstance(convs, list):
        return {}
    out: dict[str, str] = {}
    for item in convs:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("conversationId") or "").strip()
        name = str(item.get("name") or "").strip()
        if cid and name:
            out[cid] = name
    return out


def _validate_range(person: str, start: str, end: str,
                    max_days: int) -> tuple[str, datetime, datetime]:
    who = str(person or "").strip()
    if not who:
        raise ValueError("请指定要查询的人")
    start_dt, end_dt = _parse_time(start), _parse_time(end)
    if end_dt <= start_dt:
        raise ValueError("结束时间必须晚于开始时间")
    if end_dt - start_dt > timedelta(days=max_days):
        raise ValueError(f"单次最多查询 {max_days} 天，请分段查询")
    return who, start_dt, end_dt


def _split_windows(start_dt: datetime, end_dt: datetime,
                   max_days: int = MAX_RANGE_DAYS) -> list[tuple[datetime, datetime]]:
    """按 ≤max_days 天从起点切窗口；窗口首尾相接不重叠，末窗对齐 end。"""
    windows: list[tuple[datetime, datetime]] = []
    cursor = start_dt
    step = timedelta(days=max_days)
    while cursor < end_dt:
        nxt = min(cursor + step, end_dt)
        windows.append((cursor, nxt))
        cursor = nxt
    return windows


def segment_count(start: str, end: str) -> int:
    """给定时间范围需要拆成几个拉取窗口；范围非法时抛 ValueError。"""
    _, start_dt, end_dt = _validate_range("x", start, end, MAX_TOTAL_DAYS)
    return len(_split_windows(start_dt, end_dt))


async def _fetch_window(who: str, start_dt: datetime,
                        end_dt: datetime) -> tuple[list[WorkMessage], bool]:
    """单个时间窗口的 DWS 拉取：解析 + 窗口内按 messageId 去重 + 排序。"""
    cmd = [
        "chat", "+search-msg", "--sender-query", who,
        "--start", _dws_time(start_dt), "--end", _dws_time(end_dt),
        "--page-all", "--page-limit", "40", "--no-reactions", "-f", "json",
    ]
    data = await run_dws_json(cmd, timeout=180)
    if not data:
        raise RuntimeError("聊天记录拉取失败（接口无有效返回或权限不足）")
    if data.get("error"):
        detail = data.get("error") or {}
        reason = str(detail.get("message") or "接口异常")[:120]
        raise RuntimeError(f"聊天记录拉取失败：{reason}")
    messages = _messages_from_payload(data)
    complete = _is_complete(data)
    seen: set[str] = set()
    rows: list[WorkMessage] = []
    for msg in messages:
        text = _msg_text(msg)
        if not text:
            continue
        mid = _msg_id(msg)
        if mid and mid in seen:
            continue
        if mid:
            seen.add(mid)
        rows.append(WorkMessage(
            index=len(rows) + 1,
            message_id=mid,
            ts=_msg_ts(msg),
            sender=_msg_sender(msg) or who,
            conversation=_msg_conversation(msg) or "未知会话",
            text=text[:300],
        ))
    rows.sort(key=lambda r: r.ts or "")
    return rows, complete


async def _postprocess(rows: list[WorkMessage], complete: bool, who: str,
                       start_dt: datetime, end_dt: datetime,
                       workdays_only: bool = False) -> tuple[list[WorkMessage], bool]:
    """下班后过滤、工作日过滤、总量截断、prev 补齐、会话名解析。

    本功能只导出**下班后**（18:30 之后）的聊天记录，这是功能定义而不是可选开关：
    判断只在这里做一次，调用方不再各带一个 evening 参数（否则「有人说要全天」的
    请求又会把白天的私人闲聊混进来）。
    """
    kept: list[WorkMessage] = []
    for row in rows:
        dt = _parse_ts(row.ts)
        if dt is None:
            kept.append(row)  # 时间不可解析时不静默丢弃
            continue
        if workdays_only and dt.weekday() >= 5:
            continue
        if (dt.hour, dt.minute) < (EVENING_HOUR, EVENING_MINUTE):
            continue
        kept.append(row)
    rows = kept
    if len(rows) > MAX_MESSAGES:
        rows = rows[:MAX_MESSAGES]
        complete = False
    # prev 只取同会话上一条，用于短句判定；不跨会话拼接。
    last_by_conv: dict[str, str] = {}
    with_prev: list[WorkMessage] = []
    for row in rows:
        prev = last_by_conv.get(row.conversation, "")
        with_prev.append(WorkMessage(
            index=len(with_prev) + 1,
            message_id=row.message_id, ts=row.ts, sender=row.sender,
            conversation=row.conversation, text=row.text, prev=prev,
        ))
        last_by_conv[row.conversation] = row.text
    names = await _conversation_names(start_dt, end_dt)
    if names:
        with_prev = [
            WorkMessage(
                index=m.index, message_id=m.message_id, ts=m.ts, sender=m.sender,
                conversation=names.get(m.conversation, m.conversation),
                text=m.text, prev=m.prev,
            )
            for m in with_prev
        ]
    return with_prev, complete


async def fetch_work_messages(person: str, start: str, end: str,
                              workdays_only: bool = False) -> tuple[list[WorkMessage], bool]:
    """DWS 按发送者 + 时间范围拉消息（单窗口 ≤31 天）；返回 (消息列表, 是否完整)。

    只保留每天 18:30 之后的记录（功能定义，见 _postprocess）。
    """
    who, start_dt, end_dt = _validate_range(person, start, end, MAX_RANGE_DAYS)
    rows, complete = await _fetch_window(who, start_dt, end_dt)
    return await _postprocess(rows, complete, who, start_dt, end_dt,
                              workdays_only=workdays_only)


async def _llm_judge(batch: list[WorkMessage]) -> tuple[dict[int, dict], str]:
    """一次批量判定；任何异常都返回未判定，不默认算工作。"""
    try:
        from app.runtime import reply_bot as rb
    except Exception as exc:
        return {}, f"模型初始化失败：{type(exc).__name__}"
    items = [
        {"index": m.index, "time": m.ts, "conversation": m.conversation,
         "sender": m.sender, "text": m.text, "prev": m.prev}
        for m in batch
    ]
    user = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    try:
        from app.integrations.model_gateway import purpose_scope
        with purpose_scope("work_judge"):
            resp = await asyncio.wait_for(
                rb.ai_client.chat.completions.create(
                    model=rb.AGNES_MODEL,
                    messages=[{"role": "system", "content": JUDGE_SYSTEM},
                              {"role": "user", "content": user}],
                    temperature=0.0, max_tokens=1600,
                ), timeout=JUDGE_TIMEOUT)
        raw = str(resp.choices[0].message.content or "")
    except Exception as exc:
        return {}, f"模型判定异常：{type(exc).__name__}"
    try:
        from app.agent_core.json_extract import extract_json_obj
        obj = extract_json_obj(raw) or {}
        results = obj.get("results") if isinstance(obj, dict) else None
    except Exception:
        results = None
    if not isinstance(results, list):
        return {}, "模型返回格式异常"
    out: dict[int, dict] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if not any(m.index == index for m in batch):
            continue
        try:
            confidence = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        out[index] = {
            "is_work": bool(item.get("is_work")),
            "category": str(item.get("category") or "")[:20],
            "reason": str(item.get("reason") or "")[:60],
            "confidence": max(0.0, min(1.0, confidence)),
        }
    return out, ""


async def judge_work_messages(rows: list[WorkMessage]) -> tuple[list[WorkMessage], list[str]]:
    """批量判定；返回 (带判定结果的消息, 错误列表)。"""
    judged: list[WorkMessage] = []
    errors: list[str] = []
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        results, error = await _llm_judge(batch)
        if error:
            errors.append(error)
        for m in batch:
            hit = results.get(m.index)
            if not hit:
                judged.append(m)
                continue
            judged.append(WorkMessage(
                index=m.index, message_id=m.message_id, ts=m.ts, sender=m.sender,
                conversation=m.conversation, text=m.text, prev=m.prev,
                is_work=hit["is_work"], category=hit["category"],
                reason=hit["reason"], confidence=hit["confidence"],
            ))
    return judged, errors


def _fmt_ts(ts: str) -> str:
    return str(ts or "").replace("T", " ")[:16]


def format_work_records(rows: list[WorkMessage], person: str,
                        errors: list[str], complete: bool) -> str:
    work = [m for m in rows if m.is_work is True and m.confidence >= 0.6]
    unjudged = [m for m in rows
                if m.is_work is None or (m.is_work is True and m.confidence < 0.6)]
    lines: list[str] = []
    if work:
        lines.append(f"{person} 的工作聊天记录（每天 18:30 之后，共 {len(work)} 条）：")
        for m in work:
            bits = [f"{_fmt_ts(m.ts)}", f"[{m.conversation}]", m.text]
            if m.category:
                bits.append(f"（{m.category}）")
            lines.append("- " + " ".join(bits))
    else:
        lines.append(f"{person} 在该时间范围内没有判定为工作相关的聊天记录"
                     "（只统计每天 18:30 之后的消息）。")
    if unjudged:
        lines.append(f"\n另有 {len(unjudged)} 条消息模型未能判定，未计入工作记录。")
    if errors:
        lines.append("\n判定异常：" + "；".join(dict.fromkeys(errors))[:200])
    if not complete:
        lines.append("\n注意：本次结果不完整（消息过多或分页未耗尽），只返回了已取到的部分。")
    return "\n".join(lines).strip()


async def collect_work_chat(person: str, start: str, end: str,
                            workdays_only: bool = False) -> str:
    """供管理员 handler 调用：取数 + 判定 + 格式化。

    只导出每天 18:30 之后的记录（功能定义，见 _postprocess）。
    范围 ≤31 天时单窗口同步拉取；更长（如近半年）自动按 31 天切窗口循环
    拉取，跨窗口按 messageId 去重，单段失败不中断整体，只在结果尾部注明。
    """
    who, start_dt, end_dt = _validate_range(person, start, end, MAX_TOTAL_DAYS)
    windows = _split_windows(start_dt, end_dt)
    errors: list[str] = []
    if len(windows) == 1:
        rows, complete = await _fetch_window(who, start_dt, end_dt)
    else:
        merged: list[WorkMessage] = []
        seen: set[str] = set()
        complete = True
        for i, (ws, we) in enumerate(windows, 1):
            try:
                seg_rows, seg_complete = await _fetch_window(who, ws, we)
            except Exception as e:
                # 单段失败不冒充「没有记录」：记入 errors，整体标记不完整
                errors.append(f"{ws:%m-%d}~{we:%m-%d} 段拉取失败（{e}）")
                complete = False
                continue
            print(f"[WORK-CHAT] 段{i}/{len(windows)} {ws:%m-%d}~{we:%m-%d} "
                  f"取到 {len(seg_rows)} 条")
            if not seg_complete:
                complete = False
            for r in seg_rows:
                if r.message_id and r.message_id in seen:
                    continue
                if r.message_id:
                    seen.add(r.message_id)
                merged.append(r)
        merged.sort(key=lambda r: r.ts or "")
        rows, complete = merged, complete
    rows, complete = await _postprocess(
        rows, complete, who, start_dt, end_dt, workdays_only=workdays_only)
    if not rows:
        if errors:
            raise RuntimeError("；".join(errors)[:200])
        return f"{who} 在该时间范围内没有 18:30 之后的聊天记录。"
    judged, judge_errors = await judge_work_messages(rows)
    errors.extend(judge_errors)
    return format_work_records(judged, who, errors, complete)
