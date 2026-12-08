import json
import re
import time
from agent_intent import (
    _parse_json_obj, _query_candidates,
)
from directory_tools import (
    _lookup_profile_by_name,
)
from dws_client import (
    _current_dt, _find_lists, _pick, _stderr_summary, run_dws, run_dws_json,
)


# 「主人/我/本人」是对话里的称呼，不是通讯录姓名。模型会把界面上看到的
# 「职务代理人：主人」原样当参数传回来，导致 submit_leave 去通讯录查「主人」
# 并失败（实测：2026-12-08 10:35 事假提交）。这里统一归一化。
_SELF_ALIASES = frozenset({"主人", "我", "本人", "自己", "我自己", "你",
                           "机器人", "bot", "ai", "assistant"})
# 模型可能给的新键名：用户纠正时常见 agent_override。
_AGENT_ALIAS_KEYS = ("agent", "agent_override", "agent_name", "proxy", "proxy_name")


def _normalize_leave_agent(args: dict, ctx: dict) -> str:
    """从多种键名里取「职务代理人」，排除显示称呼，最终回落到申请人本人。

    优先级：agent → agent_override → agent_name/proxy（跳过「主人」这类称呼）。
    这样用户说「职务代理人：赖福彬」时，即使模型写成 agent_override，也能生效；
    若只有「主人」，则按申请人本人处理，而不是拿去通讯录里搜一个不存在的人。
    """
    for key in _AGENT_ALIAS_KEYS:
        value = str((args or {}).get(key) or "").strip()
        if value and value.lower() not in _SELF_ALIASES:
            return value
    sender = str((ctx or {}).get("sender") or "").strip()
    if sender and sender.lower() not in _SELF_ALIASES:
        return sender
    return ""



async def _tool_search_calendar(args: dict, ctx: dict) -> str:
    """F11 日程查询（只读，5min 缓存）"""
    from datetime import date as _date, timedelta as _td
    today = _date.today()
    raw = (args.get("date") or "today").strip().lower()
    days = max(1, min(int(args.get("days") or 1), 14))
    if raw in ("today", "今天", "今日"):
        start_day = today
    elif raw in ("tomorrow", "明天", "次日"):
        start_day = today + _td(days=1)
    elif raw in ("后天",):
        start_day = today + _td(days=2)
    else:
        try:
            start_day = _date.fromisoformat(raw[:10])
        except ValueError:
            return f"日期「{raw}」无效，请用 today/tomorrow/YYYY-MM-DD"
    end_day = start_day + _td(days=days - 1)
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
    if not lines:
        return f"{start_day.isoformat()}" + (f" 至 {end_day.isoformat()}" if days > 1 else "") + "没有日程安排"
    rng = start_day.isoformat() + (f" 至 {end_day.isoformat()}" if days > 1 else "")
    return f"{rng}的日程：\n" + "\n".join(lines)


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
        for k in ("message", "msg", "errorMessage"):
            if data.get(k):
                return str(data[k])[:200]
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
    for fv in res.get("formValueVOS") or []:
        if not isinstance(fv, dict):
            continue
        name = str(fv.get("name") or "").strip()
        val = str(fv.get("value") or "").strip()
        if name and val and val != "[]":
            lines.append(f"- {name}：{val[:200]}")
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


async def _tool_submit_leave(args: dict, ctx: dict) -> str:
    """发起请假审批：模板→类型→服务端时长→提交前校验→流程预演→(确认后)提交并回读"""
    leave_type = str(args.get("leave_type") or "").strip()
    start_raw = str(args.get("start") or "").strip()
    end_raw = str(args.get("end") or "").strip()
    reason = str(args.get("reason") or "").strip()
    agent = _normalize_leave_agent(args, ctx)
    hire_date = str(args.get("hire_date") or "").strip()
    if not leave_type or not start_raw:
        return "请提供请假类型(leave_type)和开始时间(start)"
    if "哺乳" in leave_type:
        return "请假发起失败：哺乳假不支持机器人提交，请在钉钉客户端发起"
    tpl = await run_dws_json(
        ["attendance", "+get-approve-template", "--type", "leave", "-f", "json"], timeout=30)
    templates = ((tpl or {}).get("data") or {}).get("templates") or []
    if not templates:
        return "请假发起失败：企业未配置可发起的请假模板"
    if len(templates) > 1:
        names = "、".join(str(t.get("formName") or "") for t in templates)
        return f"请假发起失败：有多个请假模板（{names}），请指定用哪一个"
    process_code = str(templates[0].get("processCode") or "")
    form_name = str(templates[0].get("formName") or "请假")
    schema = await run_dws_json(
        ["oa", "approval", "form-schema", "--process-code", process_code, "-f", "json"],
        timeout=45)
    content = ((schema or {}).get("result") or {}).get("content")
    try:
        items = json.loads(content or "{}").get("items") or []
    except (json.JSONDecodeError, AttributeError):
        return "请假发起失败：表单结构解析失败"
    suite = next((i for i in items if isinstance(i, dict)
                  and i.get("componentName") == "DDHolidayField"), None)
    if not suite:
        return "请假发起失败：当前模板不是标准请假套件，请在钉钉客户端发起"
    props = suite.get("props") or {}
    options = [o for o in (props.get("options") or []) if isinstance(o, dict)]
    hit = [o for o in options if leave_type == str(o.get("name") or "")]
    if not hit:
        hit = [o for o in options if leave_type and leave_type in str(o.get("name") or "")]
    if len(hit) != 1:
        names = "、".join(str(o.get("name") or "") for o in options)
        return f"请假发起失败：请假类型「{leave_type}」无法唯一匹配，可选：{names}"
    opt = hit[0]
    unit = str(opt.get("unit") or "day")
    leave_name = str(opt.get("name") or "")
    leave_code = str(opt.get("leaveCode") or "")
    t1 = _leave_time(start_raw, unit)
    t2 = _leave_time(end_raw or start_raw, unit)
    if not t1 or not t2:
        need = "日期+上午/下午" if unit == "halfDay" else "yyyy-MM-dd HH:mm"
        return f"请假发起失败：时间格式不符合「{leave_name}」的计量方式，请用 {need}"
    dur = await run_dws_json(
        ["attendance", "approve", "leave-duration", "--leave-code", leave_code,
         "--start", t1, "--end", t2, "-f", "json"], timeout=45)
    if not dur or dur.get("success") is False or dur.get("error"):
        return f"请假发起失败：服务端时长计算失败（{_dws_error_text('', dur) or '时间或类型不合法'}）"
    d_hour = dur.get("durationInHour")
    d_day = dur.get("durationInDay")
    if d_hour is None and d_day is None:
        return "请假发起失败：服务端未返回请假时长"
    check = await run_dws_json(
        ["attendance", "approve", "leave-check", "--leave-code", leave_code,
         "--process-code", process_code, "--start", _leave_check_time(t1, unit, True),
         "--end", _leave_check_time(t2, unit, False),
         "--duration-day", str(d_day if d_day is not None else 0),
         "--duration-hour", str(d_hour if d_hour is not None else 0), "-f", "json"], timeout=45)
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
    # 模板其余必填控件：部门/职位/入职日期/职务代理人/事由
    me = await run_dws_json(["contact", "user", "get-self", "-f", "json"], timeout=30)
    me_res = ((me or {}).get("result") or [{}])[0] if isinstance((me or {}).get("result"), list) else {}
    emp = me_res.get("orgEmployeeModel") if isinstance(me_res.get("orgEmployeeModel"), dict) else {}
    depts = emp.get("depts") or []
    dept_id = depts[0].get("deptId") if depts and isinstance(depts[0], dict) else None
    profile = await _lookup_profile_by_name(emp.get("orgUserName") or ctx.get("sender") or "")
    title = str(profile.get("orgTitle") or "")
    agent_id = ""
    if agent:
        aprof = await _lookup_profile_by_name(agent)
        agent_id = str(aprof.get("orgUserId") or "")
        if not agent_id:
            return f"请假发起失败：找不到职务代理人「{agent}」"
    missing = []
    for it in items:
        if not isinstance(it, dict) or not (it.get("props") or {}).get("required"):
            continue
        cname = it.get("componentName")
        label = str((it.get("props") or {}).get("label") or "")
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
            entries.append({"name": label, "value": json.dumps([agent_id], ensure_ascii=False)})
        elif cname in ("TextareaField", "TextField"):
            if not reason:
                missing.append(f"{label}（原因）")
                continue
            entries.append({"name": label, "value": reason})
        else:
            missing.append(f"{label or cname}（该控件暂不支持机器人填写）")
    if missing:
        return ("发起请假还差这些信息：" + "、".join(dict.fromkeys(missing))
                + "。补齐后再让我提交。")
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
    if fres.get("forecastSuccess") is False:
        path_desc += "（流程预演未完全成功，提交后以实际流程为准）"
    summary = (f"请假方案（{form_name}）\n"
               f"- 类型：{leave_name}\n- 时间：{t1} → {t2}\n"
               f"- 时长：{duration} {'小时' if unit in ('hour', 'halfHour', 'limitHour') else '天'}\n"
               + (f"- 事由：{reason}\n" if reason else "")
               + (f"- 职务代理人：{agent}\n" if agent else ""))
    if int(args.get("confirm") or 0) != 1:
        return (summary + f"- 审批路径：{path_desc}"
                + "\n回复「确认提交请假」后我再正式提交（提交会进入正式审批流程）。")
    cmd = ["oa", "approval", "create-instance", "--request", req_json, "-f", "json"]
    if args.get("dry_run"):
        cmd.append("--dry-run")
    else:
        cmd.append("--yes")
    out = await run_dws(cmd, timeout=60)
    data = _parse_json_obj(out) or {}
    m = re.search(r'"processInstanceId"\s*:\s*"([^"]+)"', out)
    if not m or data.get("success") is False:
        return f"请假发起失败（{_dws_error_text(out, data) or '服务端未返回实例 ID'}）"
    iid = m.group(1)
    detail = await _tool_approval_detail({"instance_id": iid}, ctx)
    return summary + f"\n已提交请假审批，实例：{iid}\n{detail[:400]}"
