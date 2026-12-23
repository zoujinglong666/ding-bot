import asyncio
import json
import os
import re
import time
from app.intent.agent_intent import (
    _name_variants, _norm_text, _parse_json_obj, _query_candidates,
)
from app.tools.directory_tools import (
    _lookup_profile_by_name,
)
from app.integrations.dws_client import (
    _current_dt, _find_lists, _pick, _stderr_summary, run_dws, run_dws_json,
)


# 「主人/我/本人」是对话里的称呼，不是通讯录姓名。模型会把界面上看到的
# 「职务代理人：主人」原样当参数传回来，导致 submit_leave 去通讯录查「主人」
# 并失败（实测：2026-12-08 10:35 事假提交）。这里统一归一化。
_SELF_ALIASES = frozenset({"主人", "我", "本人", "自己", "我自己", "你",
                           "机器人", "bot", "ai", "assistant"})
# 模型可能给的新键名：用户纠正时常见 agent_override。
_AGENT_ALIAS_KEYS = ("agent", "agent_override", "agent_name", "proxy", "proxy_name")


def _same_person(a: str, b: str) -> bool:
    """判断候选人是否就是申请人（含中英文名/昵称变体）。"""
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    return bool(_name_variants(a) & _name_variants(b))


def _normalize_leave_agent(args: dict, ctx: dict) -> str:
    """只取明确的、且不是申请人本人的职务代理人。

    2026-12-08 修复：不再回落成申请人自己，并排除与申请人同人的代理值。
    原因：代理人的职责是在请假期间代处理工作，通常不能是请假人本人；
    旧逻辑缺字段时直接填申请人，会导致审批路径错误或表单校验失败。
    """
    sender = str((ctx or {}).get("sender") or "").strip()
    for key in _AGENT_ALIAS_KEYS:
        value = str((args or {}).get(key) or "").strip()
        if not value or value.lower() in _SELF_ALIASES:
            continue
        if sender and _same_person(value, sender):
            continue
        return value
    return ""



async def _tool_search_calendar(args: dict, ctx: dict) -> str:
    """F11 日程查询（只读，5min 缓存）

    时间口径由 `app.agent_core.time_range` 一处裁决（唯一归属点）：这里只把解析出的
    区间发给日历，不再自带 today/tomorrow/后天 的解析分支——那会让同一个「最近」
    在不同工具里有不同口径（2026-12-23 线上缺陷：用户问「最近」，这里只查了今天）。
    """
    from app.agent_core import time_range
    raw_time = str((args or {}).get("time") or "").strip()
    raw_date = str((args or {}).get("date") or "").strip()
    raw_days = (args or {}).get("days")
    # time 承载用户的时间说法，优先于 date 锚点；两者都没有就是「今天」。
    expr = raw_time or raw_date
    try:
        days_hint = int(raw_days) if raw_days not in (None, "") else None
    except (TypeError, ValueError):
        days_hint = None
    rng = time_range.resolve(expr, days=days_hint)
    if rng is None:
        return (f"日期「{expr}」无法识别，请用 今天/明天/最近/本周/未来3天/YYYY-MM-DD "
                f"这类说法")
    start_day = rng.start
    end_day = rng.end
    s = f"{start_day.isoformat()}T00:00:00+08:00"
    e = f"{end_day.isoformat()}T23:59:59+08:00"
    data = await run_dws_json(["calendar", "+agenda", "--start", s, "--end", e, "-f", "json"], timeout=45)
    if data is None:
        return "日程查询失败（接口异常或权限不足），请稍后再试"
    events = ((data or {}).get("data") or {}).get("events") or []
    # QC-结构：日期可解析的条目才保留
    def _dt(v) -> str:
        """兼容 start/end 为 {dateTime:...}/{date:...} 或纯字符串两种结构"""
        if isinstance(v, dict):
            return str(v.get("dateTime") or v.get("date") or "")
        return str(v or "")

    lines = []
    for ev in events[:10]:
        if not isinstance(ev, dict):
            continue
        st = _dt(ev.get("start"))[:16].replace("T", " ")
        et = _dt(ev.get("end"))[:16].replace("T", " ")
        if not st:
            continue
        summary = _pick(ev, "summary", "title") or "（无主题）"
        lines.append(f"- {st} ~ {et} {summary}")
    rng_text = rng.text()
    # 区间被单次查询上限裁剪时必须说出来：否则「没查到」会被当成「这段时间没有」。
    note = (f"（用户要的区间超过单次查询上限，这里只查了前 {rng.days} 天）"
            if rng.truncated else "")
    if not lines:
        return f"{rng_text}没有日程安排{note}"
    return f"{rng_text}的日程：\n" + "\n".join(lines) + note


async def _tool_search_minutes(args: dict, ctx: dict) -> str:
    """F13 纪要搜索（5min 缓存）；整串查不到时按实体词重试"""
    from datetime import datetime, timedelta, timezone
    kw = (args.get("query") or "").strip()
    days = max(1, min(int(args.get("days") or 30), 90))
    tz = timezone(timedelta(hours=8))
    start = (datetime.now(tz) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00+08:00")
    base = ["minutes", "+search", "--scope", "all", "--start", start, "-f", "json"]
    candidates = _query_candidates(kw) if kw else [""]
    deadline = time.monotonic() + 80
    items, any_ok = [], False
    for cand in candidates:
        left = deadline - time.monotonic()
        if left <= 5:
            break
        cmd = list(base) + (["--query", cand] if cand else [])
        data = await run_dws_json(cmd, timeout=min(40, left))
        if data is None:
            continue
        any_ok = True
        items = ((data or {}).get("data") or {}).get("minutes") or []
        if items:
            if cand != kw:
                print(f"[TOOL] 纪要关键词「{kw}」无结果，改用「{cand}」命中 {len(items)} 条")
            break
    if not any_ok:
        return "会议纪要检索失败（接口异常或权限不足），请稍后再试"
    if not items:
        return f"最近{days}天没有找到" + (f"标题含「{kw}」的会议纪要" if kw else "会议纪要")
    lines = []
    for it in items[:8]:
        title = _pick(it, "title", "name", "subject") or "（无标题）"
        mid = _pick(it, "taskUuid", "taskId", "id")
        ts = str(_pick(it, "startTime", "createTime", "meetingStart", "gmtCreate"))[:19]
        lines.append(f"- {ts} {title}" + (f"（id: {mid}）" if mid else ""))
    tip = "找到以下会议纪要（可用 read_minutes 按 id 读取摘要与行动项）：\n"
    return tip + "\n".join(lines)


async def _tool_read_minutes(args: dict, ctx: dict) -> str:
    """F13 纪要详情：摘要 + 行动项（QC：字段缺失如实报告）"""
    data = await run_dws_json(
        ["minutes", "+detail", "--id", args["id"],
         "--artifacts", "summary", "--artifacts", "todos", "-f", "json"], timeout=80)
    if not data or data.get("ok") is False:
        return "纪要读取失败：id 可能无效或无权限"
    d = data.get("data") or data
    if d.get("error"):
        return f"纪要读取失败：{str(d.get('error'))[:150]}"
    summary = d.get("summary")
    if isinstance(summary, dict) and summary.get("error"):
        return f"纪要读取失败：{str(summary.get('error'))[:150]}"
    if isinstance(summary, dict):
        summary = _pick(summary, "content", "text", "summary") or json.dumps(summary, ensure_ascii=False)
    todos = d.get("todos")
    if isinstance(todos, list):
        todos = "\n".join(
            f"- {_pick(t, 'content', 'text', 'title', 'summary') or json.dumps(t, ensure_ascii=False)}"
            for t in todos if isinstance(t, dict)) or "（无行动项）"
    parts = []
    if summary:
        parts.append(f"[摘要]\n{str(summary)[:2500]}")
    if todos:
        parts.append(f"[行动项]\n{str(todos)[:1500]}")
    if not parts:
        return "纪要里没有可用的摘要/行动项内容"
    return "\n\n".join(parts)[:4000]


async def _tool_read_sheet(args: dict, ctx: dict) -> str:
    """F12 在线表格读取（只读；默认读第一个工作表前 60 行非空数据）。
    node 支持文档链接或 ID；返回结构兼容 {data:{sheets}} 与顶层 {sheets} 两种信封"""
    node = args["node"]
    rng = (args.get("range") or "").strip()
    lst = await run_dws_json(["sheet", "list", "--node", node, "-f", "json"], timeout=30)
    d = (lst or {}).get("data") or (lst or {})
    sheets = d.get("items") or d.get("sheets") or []
    if not sheets:
        sheets = _find_lists(d)[:1]
    if not sheets:
        return "工作表列表读取失败：该 nodeId 可能不是在线表格（可先用 search_drive 确认），或无权限"
    sheet = sheets[0]
    sid = str(_pick(sheet, "sheetId", "id"))
    sname = _pick(sheet, "name", "title") or "工作表"
    cmd = ["sheet", "range", "read", "--node", node, "-f", "json"]
    if sid and not rng:
        cmd += ["--sheet-id", sid]
    if rng:
        cmd += ["--range", rng]
    data = await run_dws_json(cmd, timeout=50)
    if data is None:
        return "表格读取失败（接口异常或权限不足），请稍后再试"
    dd = (data or {}).get("data") or (data or {})
    cells = dd.get("cells") or []

    def _cell_text(c) -> str:
        if isinstance(c, dict):
            v = c.get("value")
            if v is None:
                v = c.get("text")
            if v is None:
                v = c.get("formula")
            return "" if v is None else str(v)
        return "" if c is None else str(c)

    rows = []
    for row in cells:
        if not isinstance(row, list):
            continue
        vals = [_cell_text(c) for c in row]
        if any(v.strip() for v in vals):
            rows.append(" | ".join(vals))
    if not rows:
        return f"工作表[{sname}]该范围没有数据或读取失败"
    return f"工作表[{sname}]数据（{len(rows[:60])}行非空）：\n" + "\n".join(rows[:60])[:4000]


def _iso_cst(value: str) -> str:
    """把模型常见时间写法归一为 RFC3339（默认北京时间；只给日期时按 09:00）"""
    t = str(value or "").strip()
    if not t:
        return ""
    t = t.replace("/", "-").replace("年", "-").replace("月", "-").replace("日", " ")
    t = re.sub(r"\s+", "T", t, count=1)
    m = re.fullmatch(
        r"(\d{4})-(\d{1,2})-(\d{1,2})"
        r"(?:T(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?"
        r"(?:Z|[+-]\d{2}:?\d{2})?", t)
    if not m:
        return t
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh = int(m.group(4)) if m.group(4) else 9
    mi = int(m.group(5)) if m.group(5) else 0
    ss = int(m.group(6)) if m.group(6) else 0
    return f"{y:04d}-{mo:02d}-{d:02d}T{hh:02d}:{mi:02d}:{ss:02d}+08:00"


def _plus_hours(iso: str, hours: int) -> str:
    from datetime import datetime, timedelta
    try:
        return (datetime.fromisoformat(iso) + timedelta(hours=hours)).isoformat()
    except ValueError:
        return iso


def _dws_error_text(out: str, data: dict | None) -> str:
    """从 dws 输出里取最可读的错误原因"""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail")
            if msg:
                return str(msg)[:200]
        if err:
            return str(err)[:200]
        # 2026-12-08 修复：errorMsg=ok 是成功标识，不是错误原因。
        # 原因：create-instance 成功时只回 {"errorMsg":"ok"}，旧解析把它拼进
        # 「请假发起失败」，用户看到自相矛盾的错误提示。
        for k in ("message", "msg", "errorMessage"):
            value = data.get(k)
            if value and str(value).strip().lower() not in {"ok", "success", "0"}:
                return str(value)[:200]
    m = re.search(r'"message"\s*:\s*"([^"]+)"', out or "")
    if m:
        return m.group(1)[:200]
    return _stderr_summary((out or "").splitlines())


async def _tool_create_calendar_event(args: dict, ctx: dict) -> str:
    """建日程/约会议：先查当天日程做时间冲突检测，再按姓名邀请参会人"""
    from datetime import datetime
    title = str(args.get("title") or "").strip()
    start_raw = str(args.get("start") or "").strip()
    if not title:
        return "请提供日程标题(title)"
    if not start_raw:
        return "请提供开始时间(start)，如 2026-12-02T14:00:00+08:00"
    start = _iso_cst(start_raw)
    end = _iso_cst(str(args.get("end") or "").strip()) or _plus_hours(start, 1)
    try:
        ds, de = datetime.fromisoformat(start), datetime.fromisoformat(end)
    except ValueError:
        return f"日程创建失败：时间格式无法识别（start={start}，end={end}）"
    if de <= ds:
        return "日程创建失败：结束时间必须晚于开始时间"
    day = start[:10]
    agenda = await run_dws_json(
        ["calendar", "+agenda", "--start", f"{day}T00:00:00+08:00",
         "--end", f"{day}T23:59:59+08:00", "--limit", "100", "-f", "json"], timeout=30)
    clashes = []
    for ev in ((agenda or {}).get("data") or {}).get("events") or []:
        if not isinstance(ev, dict):
            continue
        try:
            es = datetime.fromisoformat(str((ev.get("start") or {}).get("dateTime") or ""))
            ee = datetime.fromisoformat(str((ev.get("end") or {}).get("dateTime") or ""))
        except ValueError:
            continue
        if ee > ds and es < de:
            clashes.append(f"{es.strftime('%H:%M')}-{ee.strftime('%H:%M')} "
                           f"{ev.get('summary') or '未命名日程'}")
    if clashes:
        return ("日程创建失败：该时间段与你已有日程冲突，未创建：\n"
                + "\n".join(f"- {c}" for c in clashes[:5])
                + "\n请换一个时间，或先向用户确认是否仍要创建。")
    names = [x for x in re.split(r"[,，、;；/\s]+", str(args.get("attendees") or "")) if x]
    cmd = ["calendar", "+book", "--title", title[:200], "--start", start, "--end", end]
    if names:
        cmd += ["--with", ",".join(names[:20])]
    cmd += ["-f", "json"]
    dry = bool(args.get("dry_run"))
    cmd.append("--dry-run" if dry else "--yes")  # 非交互环境必须显式确认
    out = await run_dws(cmd, timeout=60)
    data = _parse_json_obj(out)
    label = f"{ds.strftime('%m-%d %H:%M')}-{de.strftime('%H:%M')}"
    invited = f"，已邀请 {'、'.join(names[:20])}" if names else ""
    ok = bool(data) and (data.get("ok") is True or data.get("success") is True
                         or data.get("eventId") or data.get("event"))
    if ok:
        if dry:
            return f"[DRY-RUN] 将创建日程「{title}」：{label}{invited}"
        return f"已创建日程「{title}」：{label}{invited}"
    return f"日程创建失败（{_dws_error_text(out, data) or '接口异常'}）"


async def _tool_create_todo(args: dict, ctx: dict) -> str:
    """创建钉钉待办：指定 assignee 按姓名指派，否则给自己建一条"""
    task = str(args.get("title") or args.get("task") or "").strip()
    if not task:
        return "请提供待办内容(title)"
    due = _iso_cst(str(args.get("due") or "").strip())
    assignee = str(args.get("assignee") or "").strip()
    if assignee:
        cmd = ["todo", "+assign", "--to", assignee, "--task", task[:200]]
        if due:
            cmd += ["--due", due]
    else:
        cmd = ["todo", "+remind", "--task", task[:200]]
        if due:
            cmd += ["--at", due]
    cmd += ["-f", "json"]
    dry = bool(args.get("dry_run"))
    cmd.append("--dry-run" if dry else "--yes")
    out = await run_dws(cmd, timeout=45)
    data = _parse_json_obj(out)
    target = f"「{assignee}」" if assignee else "你"
    tail = f"，截止 {due[:16].replace('T', ' ')}" if due else ""
    ok = bool(data) and (data.get("ok") is True or data.get("success") is True
                         or data.get("taskId") or data.get("task"))
    if ok:
        if dry:
            return f"[DRY-RUN] 将给{target}创建待办：{task[:60]}{tail}"
        return f"已给{target}创建待办：{task[:60]}{tail}"
    return f"待办创建失败（{_dws_error_text(out, data) or '接口异常'}）"


APPROVAL_SCOPES = {
    "pending": ("list-pending", "待我处理"),
    "submitted": ("list-submitted", "我发起的"),
    "executed": ("list-executed", "我处理过的"),
    "cc": ("list-cc", "抄送我的"),
}
APPROVAL_STATUS_CN = {
    "NEW": "待处理", "RUNNING": "审批中", "COMPLETED": "已完成",
    "TERMINATED": "已终止", "CANCELED": "已撤销", "REFUSED": "已拒绝",
}


def _fmt_ms(ms) -> str:
    """毫秒时间戳 → 北京时间字符串"""
    from datetime import datetime, timedelta, timezone
    try:
        return datetime.fromtimestamp(int(ms) / 1000,
                                     timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def _approval_items(data: dict | None) -> list[dict]:
    if not isinstance(data, dict):
        return []
    res = data.get("result") if isinstance(data.get("result"), dict) else {}
    vals = res.get("values") or data.get("values") or []
    return [v for v in vals if isinstance(v, dict)]


async def _tool_list_approvals(args: dict, ctx: dict) -> str:
    """查审批：默认我的待办；也支持我发起的/我处理过的/抄送我的"""
    scope = str(args.get("scope") or "pending").strip().lower()
    sub, label = APPROVAL_SCOPES.get(scope, APPROVAL_SCOPES["pending"])
    kw = str(args.get("keyword") or "").strip()
    try:
        limit = max(1, min(int(args.get("limit") or 10), 20))  # 服务端 limit>20 会报错
    except (TypeError, ValueError):
        limit = 10
    base = ["oa", "approval", sub, "--page", "1", "--limit", str(limit), "-f", "json"]
    if args.get("days"):
        try:
            from datetime import timedelta
            to = _current_dt()
            frm = to - timedelta(days=int(args["days"]))
            base += ["--create-time-from", frm.strftime("%Y-%m-%d"),
                     "--create-time-to", to.strftime("%Y-%m-%d")]
        except (TypeError, ValueError):
            pass
    # 整串查不到时按实体词重试（「请假 张三」→「请假」/「张三」）
    candidates = _query_candidates(kw) if kw else [""]
    deadline = time.monotonic() + 70
    items, data, any_ok = [], None, False
    for cand in candidates:
        left = deadline - time.monotonic()
        if left <= 5:
            break
        cmd = list(base) + (["--query", cand] if cand else [])
        data = await run_dws_json(cmd, timeout=min(30, left))
        if not data or data.get("success") is False or data.get("error"):
            continue
        any_ok = True
        items = _approval_items(data)
        if items:
            if cand != kw:
                print(f"[TOOL] 审批关键词「{kw}」无结果，改用「{cand}」命中 {len(items)} 条")
            break
    if not any_ok:
        return f"审批查询失败（{_dws_error_text('', data) or '接口异常或权限不足'}）"
    if not items:
        return f"{label}：暂无审批"
    lines = []
    for it in items[:limit]:
        title = str(_pick(it, "title", "processName") or "未命名审批")
        status = APPROVAL_STATUS_CN.get(str(it.get("status") or ""), str(it.get("status") or ""))
        who = str(_pick(it, "originatorName") or "")
        ts = _fmt_ms(it.get("processCreateTime"))
        iid = str(_pick(it, "processInstanceId") or "")
        tid = str(_pick(it, "taskId") or "")
        bits = [x for x in (status, f"发起人 {who}" if who else "", ts) if x]
        lines.append(f"- {title}（{'，'.join(bits)}；instance: {iid}"
                     + (f"；task: {tid}" if tid else "") + "）")
    return f"{label}（{len(lines)} 条）：\n" + "\n".join(lines)


# 审批表单里的图片/附件控件（DDPhotoField / DDAttachment）值是一串 mediaId。
# 直接输出等于把内部 ID 交给模型：模型会把 ID 当正文复述，用户也看不懂。
_MEDIA_FIELD_HINTS = ("图片", "附件", "照片", "证明", "扫描件", "截图")


def _media_ids_in_value(name: str, value: str) -> list[str]:
    """从审批字段值里识别图片附件（JSON 数组的 mediaId，或单个长 ID）。"""
    text = str(value or "").strip()
    if not text:
        return []
    parsed = None
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            parsed = None
    if isinstance(parsed, list):
        ids = [str(x).strip() for x in parsed if isinstance(x, (str, int, float))]
        ids = [i for i in ids if i and not i.startswith("http")]
        if ids:
            return ids
    # 单值形态：字段名像附件，值是没有空格的长串（mediaId）
    if any(h in name for h in _MEDIA_FIELD_HINTS) and len(text) >= 16 \
            and " " not in text and not text.startswith("http"):
        return [text]
    return []


def _approval_field_display(name: str, value: str) -> tuple[str, bool]:
    """返回 (展示文本, 是否图片附件)；附件只给数量，不暴露 mediaId。"""
    ids = _media_ids_in_value(name, value)
    if ids:
        return f"[图片附件 {len(ids)} 张，需打开审批单查看原图]", True
    return str(value or "").strip()[:200], False


async def _tool_approval_detail(args: dict, ctx: dict) -> str:
    """读审批详情：表单字段 + 当前待办任务，供用户决定同意/拒绝"""
    iid = str(args.get("instance_id") or "").strip()
    if not iid:
        return "请提供审批实例 ID(instance_id)"
    data = await run_dws_json(
        ["oa", "approval", "detail", "--instance-id", iid, "-f", "json"], timeout=45)
    if not data or data.get("errcode") not in (None, 0) or data.get("error"):
        return f"审批详情读取失败（{_dws_error_text('', data) or '实例不存在或无权限'}）"
    res = data.get("result") if isinstance(data.get("result"), dict) else {}
    status_raw = str(res.get("status") or "")
    dept = str(res.get("originatorDeptName") or "")
    title = str(_pick(res, "processInstanceTitle", "title") or "").strip()
    if not title or title == iid:  # 详情接口的标题有时就是实例 ID，回退到列表里找真实标题
        look = await run_dws_json(
            ["oa", "approval", "list-submitted", "--page", "1", "--limit", "20", "-f", "json"],
            timeout=30)
        for it in _approval_items(look):
            if str(it.get("processInstanceId") or "") == iid:
                title = str(it.get("title") or "")
                break
    lines = [f"标题：{title or '未命名审批'}",
             f"状态：{APPROVAL_STATUS_CN.get(status_raw, status_raw or '未知')}",
             f"发起人：{_pick(res, 'originatorUserid') or '未知'}" + (f"（{dept}）" if dept else ""),
             f"发起时间：{_fmt_ms(res.get('createTime'))}"]
    has_attachment = False
    for fv in res.get("formValueVOS") or []:
        if not isinstance(fv, dict):
            continue
        name = str(fv.get("name") or "").strip()
        val = str(fv.get("value") or "").strip()
        if not name or not val or val == "[]":
            continue
        shown, is_media = _approval_field_display(name, val)
        if shown:
            lines.append(f"- {name}：{shown}")
        has_attachment = has_attachment or is_media
    if has_attachment:
        lines.append("说明：图片附件只显示数量——机器人无法下载审批单里的原图，"
                     "需要核对内容请打开审批单查看。")
    pending = [t for t in (res.get("tasks") or []) if isinstance(t, dict)
               and str(t.get("taskStatus") or "").upper()
               not in ("COMPLETED", "CANCELED", "TERMINATED")]
    tids = [str(t.get("taskId")) for t in pending if t.get("taskId")]
    if not tids and status_raw.upper() in ("NEW", "RUNNING"):
        tdata = await run_dws_json(
            ["oa", "approval", "tasks", "--instance-id", iid, "-f", "json"], timeout=30)
        tre = (tdata or {}).get("result") if isinstance((tdata or {}).get("result"), dict) else {}
        tids = [str(x.get("taskId")) for x in (tre.get("taskIdList") or [])
                if isinstance(x, dict) and x.get("taskId")]
    if tids:
        lines.append(f"当前待办任务：{', '.join(tids)}（同意/拒绝时用）")
    return "\n".join(lines)


async def _tool_handle_approval(args: dict, ctx: dict) -> str:
    """同意/拒绝审批（仅管理员）；只给 instance_id 时自动取当前待办 taskId"""
    iid = str(args.get("instance_id") or "").strip()
    action = str(args.get("action") or "approve").strip().lower()
    remark = str(args.get("remark") or "").strip()[:200]
    if not iid:
        return "请提供审批实例 ID(instance_id)"
    if action not in ("approve", "reject"):
        return "action 只能是 approve（同意）或 reject（拒绝）"
    tid = str(args.get("task_id") or "").strip()
    if not tid:
        tdata = await run_dws_json(
            ["oa", "approval", "tasks", "--instance-id", iid, "-f", "json"], timeout=30)
        tre = (tdata or {}).get("result") if isinstance((tdata or {}).get("result"), dict) else {}
        tids = [x.get("taskId") for x in (tre.get("taskIdList") or [])
                if isinstance(x, dict) and x.get("taskId")]
        if not tids:
            return "审批处理失败：没有找到你的待办任务（可能已处理或不属于你）"
        tid = str(tids[0])
    cmd = ["oa", "approval", action, "--instance-id", iid, "--task-id", tid]
    if remark:
        cmd += ["--remark", remark]
    cmd += ["-f", "json"]
    if args.get("dry_run"):
        cmd.append("--dry-run")
    else:
        cmd.append("--yes")
    out = await run_dws(cmd, timeout=45)
    data = _parse_json_obj(out) or {}
    compact = out.replace(" ", "")
    ok = (data.get("success") is True or data.get("errcode") == 0
          or '"success":true' in compact or '"result":true' in compact)
    act = "同意" if action == "approve" else "拒绝"
    if ok:
        if args.get("dry_run"):
            return f"[DRY-RUN] 将{act}审批 {iid}（task {tid}）{('：' + remark) if remark else ''}"
        return f"已{act}审批 {iid}（task {tid}）{('：' + remark) if remark else ''}"
    return f"审批处理失败（{_dws_error_text(out, data) or '流程已变更或无权限'}）"


def _leave_time(raw: str, unit: str) -> str:
    """按假期单位格式化起止时间：hour→yyyy-MM-dd HH:mm；day→yyyy-MM-dd；halfDay→日期 上午/下午"""
    from datetime import datetime
    t = str(raw or "").strip()
    half = "上午" if ("上午" in t or t.upper().endswith("AM")) else (
        "下午" if ("下午" in t or t.upper().endswith("PM")) else "")
    base = t.replace("上午", " ").replace("下午", " ").strip()
    try:
        dt = datetime.fromisoformat(_iso_cst(base))
    except ValueError:
        return ""
    if unit in ("hour", "halfHour", "limitHour"):
        return dt.strftime("%Y-%m-%d %H:%M")
    if unit == "halfDay":
        return (dt.strftime("%Y-%m-%d") + " " + half) if half else ""
    return dt.strftime("%Y-%m-%d")


def _leave_check_time(t: str, unit: str, start: bool) -> str:
    """leave-check 的起止口径：day 补齐 00:00/23:59，halfDay 上午/下午各补齐"""
    if unit in ("hour", "halfHour", "limitHour"):
        return t
    if unit == "day":
        return t + (" 00:00" if start else " 23:59")
    day, _, half = t.partition(" ")
    if half == "上午":
        return day + (" 00:00" if start else " 12:00")
    return day + (" 12:00" if start else " 23:59")


# ==================== 请假：模板缓存 / 单位换算 / 图片 ====================

_LEAVE_FORM_CACHE: tuple[float, dict] | None = None
_LEAVE_FORM_TTL = 1800
_SELF_INFO_CACHE: dict[str, tuple[float, dict]] = {}
_SELF_INFO_TTL = 1800
# 同一张图（路径+大小+修改时间）只上传一次：改时间/改事由会反复预览，
# 每次都重传图片会白白多等 2~3 秒。
_IMAGE_UPLOAD_CACHE: dict[str, tuple[float, str]] = {}
_IMAGE_UPLOAD_TTL = 3600


async def _self_info(ukey: str, sender: str) -> dict:
    """本人的部门 ID 与职位（30 分钟缓存）。

    这两个字段几乎不变，但旧实现每次预览都要查 get-self + 通讯录两地，
    用户感知就是「生成方案」前要愣一下。缓存后只在首单查一次。
    """
    hit = _SELF_INFO_CACHE.get(ukey)
    if hit and time.time() - hit[0] < _SELF_INFO_TTL:
        return dict(hit[1])
    me = await run_dws_json(["contact", "user", "get-self", "-f", "json"], timeout=30)
    me_res = ((me or {}).get("result") or [{}])[0] if isinstance(
        (me or {}).get("result"), list) else {}
    emp = me_res.get("orgEmployeeModel") if isinstance(
        me_res.get("orgEmployeeModel"), dict) else {}
    depts = emp.get("depts") or []
    dept_id = depts[0].get("deptId") if depts and isinstance(depts[0], dict) else None
    name = str(emp.get("orgUserName") or sender or "")
    profile = await _lookup_profile_by_name(name)
    info = {"dept_id": dept_id, "title": str(profile.get("orgTitle") or ""),
            "name": name}
    if dept_id:  # 查询失败不缓存，避免把空部门记 30 分钟
        _SELF_INFO_CACHE[ukey] = (time.time(), info)
    return info


async def _leave_form() -> tuple[dict | None, str]:
    """取请假模板与表单结构，进程内缓存 30 分钟。

    模板与表单结构几乎不变，但旧实现每次提交都要各查一次（1~3 秒/次）。
    「预览」和「确认提交」各查一遍，是用户感到「怎么又要等」的一半来源。
    """
    global _LEAVE_FORM_CACHE
    if _LEAVE_FORM_CACHE and time.time() - _LEAVE_FORM_CACHE[0] < _LEAVE_FORM_TTL:
        return _LEAVE_FORM_CACHE[1], ""
    tpl = await run_dws_json(
        ["attendance", "+get-approve-template", "--type", "leave", "-f", "json"],
        timeout=30)
    templates = ((tpl or {}).get("data") or {}).get("templates") or []
    if not templates:
        return None, "请假发起失败：企业未配置可发起的请假模板"
    if len(templates) > 1:
        names = "、".join(str(t.get("formName") or "") for t in templates)
        return None, f"请假发起失败：有多个请假模板（{names}），请指定用哪一个"
    process_code = str(templates[0].get("processCode") or "")
    form_name = str(templates[0].get("formName") or "请假")
    schema = await run_dws_json(
        ["oa", "approval", "form-schema", "--process-code", process_code, "-f", "json"],
        timeout=45)
    content = ((schema or {}).get("result") or {}).get("content")
    try:
        items = json.loads(content or "{}").get("items") or []
    except (json.JSONDecodeError, AttributeError):
        return None, "请假发起失败：表单结构解析失败"
    suite = next((i for i in items if isinstance(i, dict)
                  and i.get("componentName") == "DDHolidayField"), None)
    if not suite:
        return None, "请假发起失败：当前模板不是标准请假套件，请在钉钉客户端发起"
    form = {"process_code": process_code, "form_name": form_name,
            "items": items, "suite": suite}
    _LEAVE_FORM_CACHE = (time.time(), form)
    return form, ""


def _match_leave_option(options: list[dict], leave_type: str) -> dict | None:
    """假期类型匹配：精确 → 「选项名被用户说法包含」→ 最长包含。

    旧实现只有「精确 / 子串」两步，「值班调休」会同时命中「调休」和
    「大促值班调休」，直接报「无法唯一匹配」把用户挡在门外。
    """
    from app.flows import leave_flow
    name = leave_flow.normalize_leave_type(leave_type)
    if not name:
        return None
    exact = [o for o in options if str(o.get("name") or "") == name]
    if len(exact) == 1:
        return exact[0]
    contains = [o for o in options
                if str(o.get("name") or "") and str(o.get("name")) in name]
    if contains:
        return max(contains, key=lambda o: len(str(o.get("name") or "")))
    partial = [o for o in options if name in str(o.get("name") or "")]
    if len(partial) == 1:
        return partial[0]
    return None


def _leave_bounds(start_raw: str, end_raw: str, args: dict,
                  unit: str) -> tuple[str, str]:
    """把「日期 + 时刻/时段」翻译成该假期计量方式要求的写法。

    hour → yyyy-MM-dd HH:mm；day → yyyy-MM-dd；halfDay → yyyy-MM-dd 上午/下午
    """
    def _hm(raw: str, is_start: bool) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        day = text[:10]
        m = re.search(r"(\d{1,2}):(\d{2})", text)
        if m:
            return f"{day} {int(m.group(1)):02d}:{m.group(2)}"
        return f"{day} {'09:00' if is_start else '18:30'}"

    def _period_of(raw: str, is_start: bool) -> str:
        text = str(raw or "")
        if "上午" in text:
            return "上午"
        if "下午" in text:
            return "下午"
        m = re.search(r"(\d{1,2}):(\d{2})", text)
        if m:
            return "上午" if int(m.group(1)) < 12 else "下午"
        return "上午" if is_start else "下午"

    start_hm = _hm(start_raw, True)
    end_hm = _hm(end_raw or start_raw, False)
    if not start_hm:
        return "", ""
    if (unit in ("hour", "halfHour", "limitHour") and end_hm
            and end_hm[:10] == start_hm[:10] and end_hm[11:] <= start_hm[11:]):
        # 开始=结束只会算出 0 小时：先/后时间相同时按当天 18:30 收口
        end_hm = f"{start_hm[:10]} 18:30"
    end_day = (end_hm or start_hm)[:10]
    if unit == "halfDay":
        if bool(args.get("half_day")) or str(args.get("period") or "").strip():
            period = str(args.get("period") or "").strip() or _period_of(start_raw, True)
            return f"{start_hm[:10]} {period}", f"{end_day} {period}"
        # 整天按半天计（年假）：上午 → 下午
        return f"{start_hm[:10]} 上午", f"{end_day} 下午"
    if unit == "day":
        return start_hm[:10], end_day
    return start_hm, end_hm


async def _upload_leave_images(paths: list[str]) -> tuple[list[str], str]:
    """把本地图片上传成审批图片（DDPhotoField），返回 mediaIdV2 列表。

    DDPhotoField 的 value 是「数组转义字符串」，所以调用方再 json.dumps。
    同一张图在预览/改时间时会重复用到，这里按文件指纹做 1 小时缓存。
    """
    media_ids: list[str] = []
    now = time.time()
    for key, (ts, _) in list(_IMAGE_UPLOAD_CACHE.items()):
        if now - ts > _IMAGE_UPLOAD_TTL:
            _IMAGE_UPLOAD_CACHE.pop(key, None)
    for path in paths[:6]:
        try:
            st = os.stat(path)
            fkey = f"{path}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            fkey = path
        hit = _IMAGE_UPLOAD_CACHE.get(fkey)
        if hit:
            media_ids.append(hit[1])
            continue
        data = await run_dws_json(
            ["oa", "approval", "image", "upload", "--file", path, "-f", "json"],
            timeout=120)
        mid = str(((data or {}).get("data") or {}).get("mediaIdV2") or "")
        if not mid:
            return [], f"图片上传失败（{_dws_error_text('', data) or '未返回 mediaIdV2'}）"
        _IMAGE_UPLOAD_CACHE[fkey] = (time.time(), mid)
        media_ids.append(mid)
    return media_ids, ""


def _explicit_leave_agent(args: dict, ctx: dict | None = None) -> str:
    """只取用户明确给出的代理人，排除称呼和申请人本人。

    2026-12-08 修复：复用统一归一化，禁止申请人自己当代理人。
    原因：模板填写或模型改写时可能把申请人名字填进代理人字段，审批路径会错。
    """
    return _normalize_leave_agent(args, ctx or {})


def _leave_draft_changed(draft: dict, incoming: dict) -> bool:
    """确认时若用户改了任何一项，必须重算方案，不能直接提交旧请求。"""
    for name in ("leave_type", "start", "end", "reason", "agent", "hire_date"):
        new = str(incoming.get(name) or "").strip()
        if new and new != str(draft.get(name) or "").strip():
            return True
    # 半天/全天切换：只有这句话本身带了日期时才比较，避免确认时误判为「改过」
    if "half_day" in incoming:
        if bool(incoming.get("half_day")) != bool(draft.get("half_day")):
            return True
        if str(incoming.get("period") or "") != str(draft.get("period") or ""):
            return True
    return False


def _clean_leave_question(ctx: dict) -> str:
    """原问题去掉「随消息发了一张图片」的括号说明，避免描述被当成日期/事由。"""
    question = str((ctx or {}).get("question") or "")
    return re.sub(r"\n?（用户随消息发了.*?）\s*$", "", question, flags=re.S).strip()


def _question_leave_slots(ctx: dict) -> dict:
    """从原问题里补槽位（模型只给了半句话时兜底）。"""
    from app.flows import leave_flow
    question = _clean_leave_question(ctx)
    if not question:
        return {}
    return leave_flow.parse_leave_request(question)


async def _none():
    return None


async def _tool_submit_leave(args: dict, ctx: dict) -> str:
    """发起请假审批：一句话解析 → 方案 → 一次确认 → 直接提交。

    线上反馈「太慢、要问好几遍」，根因有三：
    1. 缺字段时返回一句「还差这些信息」，用户补充后整条链从零重跑；
    2. 模板/表单结构/入职日期/代理人每轮都重新查、重新问；
    3. 图片控件（DDPhotoField）此前直接判为「不支持」，病假条永远传不上去。
    现在：草稿复用 + 模板缓存 + 默认值记忆 + 图片上传，全程最多问 1~2 次。
    """
    from app.flows import leave_flow
    from app.tools import media_registry
    ukey = str(ctx.get("sender_id") or ctx.get("sender") or "").strip()
    key = leave_flow.draft_key(ctx.get("chat_id") or "", ctx.get("sender_id") or "",
                               ctx.get("sender") or "")
    if args.get("cancel"):
        leave_flow.drop_draft(key)
        return "已取消这次请假，没有提交任何审批。"
    confirm = int(args.get("confirm") or 0) == 1

    explicit = {
        "leave_type": leave_flow.normalize_leave_type(args.get("leave_type") or ""),
        "start": str(args.get("start") or "").strip(),
        "end": str(args.get("end") or "").strip(),
        "reason": str(args.get("reason") or "").strip(),
        "agent": _explicit_leave_agent(args, ctx),
        "hire_date": str(args.get("hire_date") or "").strip(),
    }
    draft = leave_flow.load_draft(key)
    # 模型没给全时，从原话里补（「明天上午请半天病假」→ 类型/时间/半天/事由）
    # 原话里的入职日期/代理人片段不能当成请假日期/事由，先剥掉再解析
    q_ctx = ctx
    if explicit.get("hire_date") or explicit.get("agent"):
        q_ctx = {**ctx, "question": leave_flow.strip_supplement(
            _clean_leave_question(ctx),
            str(explicit.get("hire_date") or ""),
            str(explicit.get("agent") or ""))}
    slots = _question_leave_slots(q_ctx)
    qtext = _clean_leave_question(ctx)
    has_date = leave_flow.has_date(qtext)
    # 确认句（「确认提交请假」）里剩下的字眼不是请假事由，不能覆盖已确定的方案
    seed_names = ("leave_type",) if confirm else ("leave_type", "reason")
    for name in seed_names:
        if not explicit.get(name) and slots.get(name):
            explicit[name] = slots[name]
    # 没有明确日期时不要用槽位里的「今天」兜底，否则「改成下午」会把日期改错
    if not explicit["start"] and has_date and slots.get("start"):
        explicit["start"] = slots["start"]
        explicit["end"] = slots.get("end") or slots["start"]
    # 「改成全天 / 改成下午」这类只改时段、不带日期的说法要单独识别：
    # 否则会被当成「没变化」直接提交旧方案。
    full_day_req = bool(re.search(r"全天|整天|一整天", qtext))
    period_req = ""
    if not full_day_req and not has_date:
        m = re.search(r"上午|下午|晚上", qtext)
        if m:
            period_req = "下午" if m.group(0) in ("下午", "晚上") else "上午"
    if full_day_req:
        explicit["half_day"] = False
        explicit["period"] = ""
    elif has_date and slots.get("start") and (slots.get("half_day") or slots.get("period")):
        explicit["half_day"] = True
        explicit["period"] = slots.get("period") or ""
    if explicit["start"] and not explicit["end"]:
        # 确认时用户没给结束时间：沿用草稿同一天的结束时间，
        # 否则会被默认成「开始=结束」，时长算成 0。
        draft_end = str(draft.get("end") or "").strip()
        explicit["end"] = (draft_end
                           if draft_end[:10] == explicit["start"][:10]
                           else explicit["start"])

    recent_photo = media_registry.recent_path(
        ctx.get("chat_id") or "", ctx.get("sender_id") or "", ctx.get("sender") or "")
    # 确认且没有任何变化：直接提交已预演过的请求（只发 create-instance + 回读）
    if (confirm and draft.get("req_json") and not full_day_req and not period_req
            and not _leave_draft_changed(draft, explicit)
            and not (recent_photo and not draft.get("images"))):
        return await _leave_submit_request(
            dict(draft["req_json"]), str(draft.get("summary") or ""),
            str(draft.get("form_name") or ""), args, ctx, key)

    for name, value in explicit.items():
        if name in ("half_day", "period"):
            continue
        if value not in (None, "", []):
            draft[name] = value
    if "half_day" in explicit:
        draft["half_day"] = bool(explicit.get("half_day"))
        draft["period"] = str(explicit.get("period") or "")
    # 只改时段：沿用草稿里的日期，只调整钟点
    _day = str(draft.get("start") or "")[:10]
    if _day and full_day_req:
        draft["start"], draft["end"] = f"{_day} 09:00", f"{_day} 18:30"
    elif _day and period_req:
        morning = period_req == "上午"
        draft["half_day"] = True
        draft["period"] = period_req
        draft["start"] = f"{_day} {'09:00' if morning else '14:00'}"
        draft["end"] = f"{_day} {'12:00' if morning else '18:30'}"
    leave_type = str(draft.get("leave_type") or "").strip()
    reason = str(draft.get("reason") or "").strip()
    agent = (str(draft.get("agent") or "").strip()
             or leave_flow.user_default(ukey, "agent"))
    # 2026-12-08 修复：草稿/默认值里若存了申请人自己，视为未填写。
    # 原因：代理人不能是请假人本人，旧默认值会生成错误审批路径。
    if agent and _same_person(agent, str((ctx or {}).get("sender") or "")):
        agent = ""
    hire_date = (str(draft.get("hire_date") or "").strip()
                 or leave_flow.user_default(ukey, "hire_date"))

    if not leave_type:
        leave_flow.save_draft(key, draft)
        return ("这是哪种假？回一句「事假 / 年假 / 调休 / 病假」就行，"
                "其他类型直接说名字也可以。")
    if "哺乳" in leave_type:
        return "请假发起失败：哺乳假不支持机器人提交，请在钉钉客户端发起"
    if not draft.get("start"):
        leave_flow.save_draft(key, draft)
        return ("请哪天开始？说「明天」「下周一」「9号」都行；"
                "只请半天的话带上上午/下午。")

    form, err = await _leave_form()
    if not form:
        return err
    process_code = form["process_code"]
    form_name = form["form_name"]
    props = form["suite"].get("props") or {}
    options = [o for o in (props.get("options") or []) if isinstance(o, dict)]
    opt = _match_leave_option(options, leave_type)
    if not opt:
        names = "、".join(str(o.get("name") or "") for o in options)
        return f"请假类型「{leave_type}」不在表单里，可选：{names}"
    unit = str(opt.get("unit") or "day")
    leave_name = str(opt.get("name") or "")
    leave_code = str(opt.get("leaveCode") or "")

    s_raw, e_raw = _leave_bounds(str(draft.get("start") or ""),
                                 str(draft.get("end") or ""), draft, unit)
    t1 = _leave_time(s_raw, unit)
    t2 = _leave_time(e_raw, unit)
    if not t1 or not t2:
        need = "日期+上午/下午" if unit == "halfDay" else "yyyy-MM-dd HH:mm"
        return f"请假发起失败：时间格式不符合「{leave_name}」的计量方式，请用 {need}"

    if not reason:
        reason = leave_flow.default_reason(leave_name)
        draft["reason"] = reason

    # 互不依赖的请求并行发出：服务端时长、本人档案、代理人档案、图片上传
    image_paths = [str(p) for p in (args.get("images") or []) if p] or (
        [recent_photo] if recent_photo else [])
    need_image = any(isinstance(i, dict)
                     and str(i.get("componentName")) in ("DDPhotoField", "DDAttachment")
                     for i in form["items"])
    dur_task = run_dws_json(
        ["attendance", "approve", "leave-duration", "--leave-code", leave_code,
         "--start", t1, "--end", t2, "-f", "json"], timeout=45)
    me_task = _self_info(ukey, str(ctx.get("sender") or ""))
    agent_task = _lookup_profile_by_name(agent) if agent else _none()
    image_task = (_upload_leave_images(image_paths) if (need_image and image_paths)
                  else _none())
    dur, me_info, aprof, uploaded = await asyncio.gather(
        dur_task, me_task, agent_task, image_task)
    media_ids, image_err = uploaded if isinstance(uploaded, tuple) else ([], "")

    if not dur or dur.get("success") is False or dur.get("error"):
        return (f"请假发起失败：服务端时长计算失败（"
                f"{_dws_error_text('', dur) or '时间或类型不合法'}）")
    d_hour = dur.get("durationInHour")
    d_day = dur.get("durationInDay")
    if d_hour is None and d_day is None:
        return "请假发起失败：服务端未返回请假时长"
    check = await run_dws_json(
        ["attendance", "approve", "leave-check", "--leave-code", leave_code,
         "--process-code", process_code, "--start", _leave_check_time(t1, unit, True),
         "--end", _leave_check_time(t2, unit, False),
         "--duration-day", str(d_day if d_day is not None else 0),
         "--duration-hour", str(d_hour if d_hour is not None else 0), "-f", "json"],
        timeout=45)
    if not check or check.get("success") is False or check.get("error"):
        return ("请假发起失败：提交前校验未通过（"
                + (_dws_error_text('', check) or "时间段冲突或余额不足") + "）")
    duration = d_hour if unit in ("hour", "halfHour", "limitHour") else d_day
    attend_label = str(props.get("attendTypeLabel") or "")
    if not attend_label:
        push_tag = str((props.get("push") or {}).get("pushTag") or "")
        attend_label = (push_tag + "类型") if push_tag else ""
    corp_id = str(dur.get("corpId") or "")
    ext = dict(dur)
    ext.update({"key": leave_code, "leaveParams": [corp_id, leave_code, t1, t2, None]})
    entries = [{
        "id": props.get("id"),
        "name": json.dumps(props.get("label") or [], ensure_ascii=False),
        "value": json.dumps([t1, t2, duration, unit, leave_name, attend_label],
                            ensure_ascii=False),
        "extValue": json.dumps(ext, ensure_ascii=False),
    }]

    dept_id = (me_info or {}).get("dept_id")
    title = str((me_info or {}).get("title") or "")
    agent_id = str((aprof or {}).get("orgUserId") or "")
    if agent and not agent_id:
        return f"请假发起失败：找不到职务代理人「{agent}」，换个同事的名字试试"

    missing: list[str] = []
    skipped: list[str] = []
    for it in form["items"]:
        if not isinstance(it, dict):
            continue
        it_props = it.get("props") or {}
        cname = it.get("componentName")
        label = str(it_props.get("label") or "")
        required = bool(it_props.get("required"))
        if cname == "DDHolidayField":
            continue
        if cname == "DepartmentField":
            if not dept_id:
                missing.append("部门")
                continue
            entries.append({"name": label, "value": str(dept_id)})
        elif cname == "TextField" and "职位" in label:
            if not title:
                missing.append("申请人职位")
                continue
            entries.append({"name": label, "value": title})
        elif cname == "DDDateField":
            if not hire_date:
                missing.append(f"{label}（yyyy-MM-dd）")
                continue
            entries.append({"name": label, "value": _iso_cst(hire_date)[:10]})
        elif cname == "InnerContactField":
            if not agent_id:
                missing.append(f"{label}（姓名）")
                continue
            entries.append({"name": label,
                            "value": json.dumps([agent_id], ensure_ascii=False)})
        elif cname in ("TextareaField", "TextField"):
            if not reason and required:
                missing.append(f"{label}（原因）")
                continue
            if reason:
                entries.append({"name": label, "value": reason})
        elif cname in ("DDPhotoField", "DDAttachment"):
            # 图片/附件是选填：有就传（病假条、就诊证明），没有不影响提交
            if media_ids:
                entries.append({"name": label,
                                "value": json.dumps(media_ids, ensure_ascii=False)})
            elif required:
                missing.append(f"{label}（把照片/附件发我，我一并提交）")
        elif required:
            missing.append(f"{label or cname}（该控件暂不支持机器人填写）")
        else:
            skipped.append(label or str(cname))
    if image_err:
        print(f"[LEAVE] {image_err}")
    if missing:
        uniq = list(dict.fromkeys(missing))
        tip = "；入职日期只需说一次，我会记住" if any("入职日期" in m for m in uniq) else ""
        leave_flow.save_draft(key, draft)
        return ("还差：" + "、".join(uniq)
                + "。补一句就行，其他信息我已经记下了" + tip + "。")
    if not dept_id:
        return "请假发起失败：未取到你的部门 ID"
    req = {"processCode": process_code, "deptId": int(dept_id),
           "formComponentValues": entries}
    req_json = json.dumps(req, ensure_ascii=False)
    fc = await run_dws_json(
        ["oa", "approval", "forecast-process", "--request", req_json, "-f", "json"],
        timeout=45)
    if not fc or fc.get("success") is False or fc.get("error"):
        return f"请假发起失败：流程预演未通过（{_dws_error_text('', fc) or '字段或部门不合法'}）"
    fres = fc.get("result") if isinstance(fc.get("result"), dict) else {}
    acts = [str(a.get("activityName")) for a in (fres.get("workflowActivityRuleVOs") or [])
            if isinstance(a, dict) and a.get("activityName")]
    path_desc = " → ".join(acts) if acts else "未能解析审批路径"
    if fres.get("forecastSuccess") is False and not acts:
        path_desc += "（提交后以实际流程为准）"
    unit_label = "小时" if unit in ("hour", "halfHour", "limitHour") else "天"
    photo_hint = ""
    if not media_ids and "病假" in leave_name:
        photo_hint = "\n（有病假条/就诊记录可以拍照发我，我一并传上去）"
    summary = (f"请假方案（{form_name}）\n"
               f"- 类型：{leave_name}\n- 时间：{t1} → {t2}\n"
               f"- 时长：{duration} {unit_label}\n"
               f"- 事由：{reason}\n"
               + (f"- 职务代理人：{agent}\n" if agent else "")
               + (f"- 图片：已附 {len(media_ids)} 张\n" if media_ids else "")
               + f"- 审批路径：{path_desc}")

    # 记住这两个几乎不变的字段，下次不再问
    leave_flow.remember_user_default(ukey, hire_date=hire_date, agent=agent)
    leave_flow.save_draft(key, {**draft, "req_json": req, "summary": summary,
                                "form_name": form_name, "images": image_paths})

    if not confirm:
        return (summary + photo_hint
                + "\n回复「确认提交请假」我就正式提交（也可以说「改成明天下午」）。")
    return await _leave_submit_request(req, summary, form_name, args, ctx, key)


async def _find_recent_leave_instance(args: dict) -> str:
    """create-instance 没回实例号时，从「我发起的」里按表单和时间找回。"""
    from app.flows import leave_flow
    # 2026-12-08 修复：补实例号回查。
    # 原因：钉钉 create-instance 只回 errorMsg=ok，但审批已真实创建；旧逻辑
    # 既误报失败，也拿不到实例号，用户无法核对审批状态。
    data = await run_dws_json(
        ["oa", "approval", "list-submitted", "--page", "1", "--limit", "20", "-f", "json"],
        timeout=30)
    lt = leave_flow.normalize_leave_type(args.get("leave_type") or "")
    start = str(args.get("start") or "").strip()[:16]
    end = str(args.get("end") or "").strip()[:16]
    now_ms = int(time.time() * 1000)
    for item in _approval_items(data):
        form = re.sub(r"<br\s*/?>", "\n", str(item.get("formMassage") or ""))
        if lt and lt not in form:
            continue
        if start and start not in form:
            continue
        if end and end not in form:
            continue
        created = int(item.get("processCreateTime") or 0)
        if created and abs(now_ms - created) > 15 * 60 * 1000:
            continue
        iid = str(item.get("processInstanceId") or "").strip()
        if iid:
            return iid
    return ""


async def _leave_submit_request(req: dict, summary: str, form_name: str,
                                args: dict, ctx: dict, key: str) -> str:
    """提交请假单并回读详情；成功后清掉草稿与图片登记。"""
    from app.flows import leave_flow
    from app.tools import media_registry
    req_json = json.dumps(req, ensure_ascii=False)
    cmd = ["oa", "approval", "create-instance", "--request", req_json, "-f", "json"]
    if args.get("dry_run"):
        cmd.append("--dry-run")
    else:
        cmd.append("--yes")
    out = await run_dws(cmd, timeout=60)
    data = _parse_json_obj(out) or {}
    if args.get("dry_run"):
        # --dry-run 只回显将要发送的请求体，不含 processInstanceId，不能按正式提交判断
        if data.get("error") or data.get("success") is False:
            return f"[DRY-RUN] 请假单校验未通过（{_dws_error_text(out, data)}）"
        return f"[DRY-RUN] 请假单已通过服务端校验，未实际提交。\n{summary}"
    m = re.search(r'"processInstanceId"\s*:\s*"([^"]+)"', out)
    compact = re.sub(r"\s+", "", out)
    # 2026-12-08 修复：errorMsg=ok / errcode=0 / success=true 都算提交成功。
    # 原因：钉钉成功响应可能不回实例号，旧代码仅凭缺实例号就报失败，
    # 实际审批已创建，导致用户重复提交和信任受损。
    success = bool(m) or data.get("success") is True or data.get("errcode") == 0 \
        or str(data.get("errorMsg") or "").strip().lower() in {"ok", "success"} \
        or '"errorMsg":"ok"' in compact or '"errcode":0' in compact
    if data.get("success") is False or (not success and data.get("error")):
        return f"请假发起失败（{_dws_error_text(out, data) or '服务端未返回成功标识'}）"
    if not success:
        return "请假发起失败（服务端未返回成功标识，请到钉钉审批里确认是否已创建）"
    iid = m.group(1) if m else await _find_recent_leave_instance(args)
    leave_flow.drop_draft(key)
    media_registry.take(ctx.get("chat_id") or "", ctx.get("sender_id") or "",
                        ctx.get("sender") or "")
    if not iid:
        return f"{summary}\n已提交请假审批（钉钉未回传实例号，可在「我发起的」查看）"
    detail = await _tool_approval_detail({"instance_id": iid}, ctx)
    return f"{summary}\n已提交请假审批，实例：{iid}\n{detail[:400]}"
