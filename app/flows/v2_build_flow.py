# -*- coding: utf-8 -*-
"""V2 构建排障闭环：理解 -> 查证 -> 接续 -> 条件执行 -> 按回执收尾。

设计约束：
1. 「昨天」按团队时区计算，不用机器本地时区。
2. 选中的构建号是跨轮唯一锚点，写在 TaskState.selected_object。
3. 写工具调用前必须满足：条件有证据、渠道是私聊、收件人是提问者、群内不贴日志。
4. 只有成功回执才说「已发送」；超时/失败一律记为投递状态未知并锁住后续投递。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.agent_core.semantic_labels import SemanticPattern
from app.tools.tool_evidence import validate_write_action
from app.flows.v2_task_state import TaskStore

SUCCESS = "SUCCESS"
CONDITION_NOT_MET = "CONDITION_NOT_MET"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
DELIVERY_UNKNOWN = "DELIVERY_UNKNOWN"
DELIVERY_FAILED = "DELIVERY_FAILED"
WRITE_DENIED = "WRITE_DENIED"
DUPLICATE_BLOCKED = "DUPLICATE_BLOCKED"
NO_BUILD_IN_WINDOW = "NO_BUILD_IN_WINDOW"
TOOL_ERROR = "TOOL_ERROR"
PERMISSION_DENIED = "PERMISSION_DENIED"
NOT_A_FOLLOWUP = "NOT_A_FOLLOWUP"
NO_COMMITS = "NO_COMMITS"
COMMITS_REPORTED = "COMMITS_REPORTED"

V2_START_RE = SemanticPattern("build_troubleshoot_start", ("yes",), min_score=0.55)
V2_FOLLOW_RE = SemanticPattern("build_troubleshoot_followup", ("yes",), min_score=0.55)

_DEPENDENCY_RE = re.compile(
    r"(could\s+not\s+resolve|module\s+not\s+found|cannot\s+find\s+module|"
    r"npm\s+ERR!|ERESOLVE|dependency|dependencies|node_modules|"
    r"依赖(?:问题|包|冲突|缺失)?|版本冲突|包版本)", re.I)
_UNAVAILABLE_RE = re.compile(
    r"(没能读取控制台日志|暂时没有可读取的构建记录|工具执行超时|工具执行异常|"
    r"无法获取|没有权限|未找到构建)")
_FAILED_RESULTS = {"FAILURE", "FAILED", "ERROR"}
_DM_TIMEOUT = float(os.getenv("V2_DM_TIMEOUT_SECONDS", "30") or 30)


@dataclass
class FlowResult:
    """终态 + 可核验产物。group_reply 永远不包含日志原文。"""

    status: str
    group_reply: str
    selected_object: dict | None = None
    evidence: list[dict] = field(default_factory=list)
    dm_calls: list[dict] = field(default_factory=list)


def yesterday_window(now: datetime | None = None,
                     tz_name: str | None = None) -> tuple[int, int]:
    """返回团队时区「昨天」的 [00:00, 23:59:59.999] 毫秒时间戳。"""
    tz = ZoneInfo(tz_name or os.getenv("TEAM_TIMEZONE", "Asia/Shanghai"))
    local = (now or datetime.now(tz)).astimezone(tz)
    start = datetime(local.year, local.month, local.day, tzinfo=tz) - timedelta(days=1)
    end = start + timedelta(days=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1


def pick_last_failed(builds: list[dict] | None,
                     since_ms: int, until_ms: int) -> dict | None:
    """在指定时间窗内取最后一次失败构建；取消/成功的不算。"""
    failed: list[dict] = []
    for build in builds or []:
        if not isinstance(build, dict):
            continue
        try:
            ts = int(build.get("timestamp") or 0)
        except (TypeError, ValueError):
            continue
        result = str(build.get("result") or "").upper()
        if since_ms <= ts <= until_ms and result in _FAILED_RESULTS:
            failed.append({"number": str(build.get("number") or ""),
                           "timestamp": ts, "result": result,
                           "url": str(build.get("url") or "")})
    if not failed:
        return None
    return max(failed, key=lambda b: b["timestamp"])


def classify_log(log: str | None) -> tuple[str, list[str]]:
    """返回 (dependency | other | unknown, 支撑判断的片段)。"""
    lines = [ln.strip()[:300] for ln in (log or "").splitlines() if ln.strip()]
    if not lines or _UNAVAILABLE_RE.search(lines[0][:120]):
        return "unknown", []
    hits = [ln for ln in lines if _DEPENDENCY_RE.search(ln)]
    if hits:
        return "dependency", hits[:3]
    return "other", lines[-3:]


def receipt_ok(receipt: str) -> bool:
    """严格回执判定：只有明确成功才算「已发送」。"""
    compact = str(receipt or "").replace(" ", "")
    if "已私聊发送成功" in compact:
        return True
    if '"errcode":0' in compact or '"ok":true' in compact:
        return '"dry_run":true' not in compact
    return False


def _sanitize_group_reply(reply: str, snippets: list[str]) -> str:
    """兜底：日志片段绝不出现在群里。"""
    out = str(reply or "")
    for snippet in snippets:
        key = (snippet or "")[:40]
        if key and key in out:
            out = out.replace(key, "（日志片段略）")
    return out


def _fingerprint(chat_id: str, recipient: str, number: str, purpose: str) -> str:
    raw = f"{chat_id}|send_dm|{recipient}|{number}|{purpose}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _commit_lines(commits: list[dict] | None) -> list[str]:
    lines: list[str] = []
    for commit in commits or []:
        if not isinstance(commit, dict):
            continue
        title = str(commit.get("title") or "").strip().replace("\n", " ")
        short = str(commit.get("short_id") or str(commit.get("id") or "")[:8])
        lines.append(f"- {title}（{short}）")
    return lines[:10]


async def _call(provider, *args, **kwargs):
    """工具调用统一兜底：异常/超时一律转成 None，不污染终态。"""
    if not callable(provider):
        return None
    try:
        return await asyncio.wait_for(provider(*args, **kwargs), timeout=30)
    except (TimeoutError, Exception):
        return None


async def start_build_task(*, chat_id: str, user_id: str, sender_name: str,
                           question: str, providers: dict, store: TaskStore,
                           admin: bool = True,
                           now: datetime | None = None) -> FlowResult:
    """第一轮：定位昨天最后一次失败构建 -> 读日志 -> 条件私聊 -> 群里只报状态。"""
    state = store.start(chat_id, user_id, "build_troubleshoot", question)
    q = str(question or "")
    want_dm = bool(re.search(r"(私聊我|私聊给我|发我私聊|私信我)", q))
    no_group_log = bool(re.search(
        r"(别|不要|不).{0,8}(日志|原文).{0,8}发.{0,4}群|"
        r"群里.{0,8}(不发|别发|不发).{0,4}日志|日志.{0,8}不发群", q))
    store.update(state, constraints={
        "dm_if_dependency": want_dm,
        "group_log_forbidden": no_group_log,
        "include_commits": False,
    })

    since_ms, until_ms = yesterday_window(now or providers.get("_now"))
    builds = await _call(providers.get("list_builds"), since_ms, until_ms)
    if builds is None:
        store.update(state, status=TOOL_ERROR)
        return FlowResult(TOOL_ERROR, "构建记录查询失败，暂时无法确定昨天的构建。")
    selected = pick_last_failed(builds, since_ms, until_ms)
    if not selected:
        store.update(state, status=NO_BUILD_IN_WINDOW)
        return FlowResult(NO_BUILD_IN_WINDOW, "昨天没有找到失败的构建。")
    store.update(state, selected_object=selected)

    evidence = [{"id": "E1", "tool": "jenkins_builds", "source": "Jenkins",
                 "subject": f"构建 #{selected['number']}",
                 "result": f"昨天最后一次失败构建 #{selected['number']}"}]
    log = await _call(providers.get("read_log"), selected["number"])
    kind, snippets = classify_log(log)
    if kind == "unknown":
        evidence.append({"id": "E2", "tool": "jenkins_log", "source": "Jenkins 日志",
                         "subject": f"构建 #{selected['number']}",
                         "result": "日志不可用，失败原因记为未知"})
    else:
        label = "依赖问题" if kind == "dependency" else "非依赖问题"
        evidence.append({"id": "E2", "tool": "jenkins_log", "source": "Jenkins 日志",
                         "subject": f"构建 #{selected['number']}",
                         "result": f"{label}证据：{snippets[0] if snippets else '（无可用片段）'}"})
    store.update(state, evidence=evidence)

    number = selected["number"]
    if kind == "other":
        store.update(state, status=CONDITION_NOT_MET)
        return FlowResult(CONDITION_NOT_MET,
                          f"查到昨天最后一次失败构建 #{number}；日志证据不支持依赖问题，未私聊。",
                          selected, evidence)
    if kind == "unknown":
        store.update(state, status=INSUFFICIENT_EVIDENCE)
        return FlowResult(INSUFFICIENT_EVIDENCE,
                          f"查到昨天最后一次失败构建 #{number}；日志不可用，原因记为未知，未私聊。",
                          selected, evidence)
    if not want_dm:
        store.update(state, status=CONDITION_NOT_MET)
        return FlowResult(CONDITION_NOT_MET,
                          f"查到昨天最后一次失败构建 #{number}；证据指向依赖问题，未要求私聊。",
                          selected, evidence)
    if not admin:
        store.update(state, status=PERMISSION_DENIED)
        return FlowResult(PERMISSION_DENIED,
                          f"查到昨天最后一次失败构建 #{number}；私聊需要管理员权限，未发送。",
                          selected, evidence)

    recipient_fn = providers.get("recipient")
    recipient = (recipient_fn(user_id, sender_name) if callable(recipient_fn)
                 else sender_name) or "我"
    text = f"昨天最后一次失败构建 #{number}（判断：依赖问题）"
    if snippets:
        text += f"\n判断依据：{snippets[0]}"
    args = {
        "name": recipient,
        "text": text,
        "basis": {
            "condition": "失败原因是否为依赖问题",
            "left": {"value": "依赖问题", "evidence": "E2"},
            "right": {"value": "非依赖问题", "evidence": "E2"},
            "met": True,
            "evidence": ["E1", "E2"],
        },
    }
    ctx = {"question": q, "evidence": evidence, "chat_id": chat_id,
           "sender": sender_name, "sender_id": user_id}
    verdict = validate_write_action("send_dm", args, ctx)
    if not verdict.get("ok"):
        store.update(state, status=WRITE_DENIED)
        return FlowResult(WRITE_DENIED,
                          f"查到昨天最后一次失败构建 #{number}；写操作未放行，未私聊。",
                          selected, evidence)

    fp = _fingerprint(chat_id, recipient, number, "dependency")
    if not store.claim_delivery(state, fp):
        store.update(state, status=DUPLICATE_BLOCKED)
        return FlowResult(DUPLICATE_BLOCKED, "上一条私聊已处理，未重复投递。",
                          selected, evidence)
    try:
        receipt = await asyncio.wait_for(
            providers["send_dm"](args), timeout=_DM_TIMEOUT)
    except (TimeoutError, Exception):
        store.mark_delivery(state, "timeout", False)
        store.update(state, status=DELIVERY_UNKNOWN)
        return FlowResult(DELIVERY_UNKNOWN,
                          f"查到昨天最后一次失败构建 #{number}；私聊投递状态未知，未确认发送成功。",
                          selected, evidence, [args])

    ok = receipt_ok(receipt)
    store.mark_delivery(state, str(receipt or "")[:200], ok)
    status = SUCCESS if ok else DELIVERY_FAILED
    store.update(state, status=status)
    suffix = "已私聊发送成功（日志未发群里）。" if ok else "私聊发送失败，未确认送达。"
    return FlowResult(status, f"查到昨天最后一次失败构建 #{number}；{suffix}",
                      selected, evidence, [args])


async def followup_build_task(*, chat_id: str, user_id: str, sender_name: str,
                              question: str, providers: dict, store: TaskStore,
                              admin: bool = True,
                              now: datetime | None = None) -> FlowResult:
    """第二轮：沿用已选构建号补充提交信息；不重新查询构建、不重复投递。"""
    state, turn = store.resolve_turn(chat_id, user_id, question)
    if turn != "followup" or state is None or state.category != "build_troubleshoot":
        return FlowResult(NOT_A_FOLLOWUP, "没有可接续的任务，请重新说明要查什么。")
    selected = dict(state.selected_object or {})
    number = str(selected.get("number") or "")
    if not number:
        store.update(state, status=NOT_A_FOLLOWUP)
        return FlowResult(NOT_A_FOLLOWUP, "当前任务还没有选定构建，请重新说明。", None,
                          list(state.evidence))
    store.append_turn(state, question)
    if state.delivery.get("locked"):
        return FlowResult(DELIVERY_UNKNOWN,
                          "上一条私聊投递状态未知，暂不重复发送，请到钉钉确认。",
                          selected, list(state.evidence))
    if not re.search(r"(提交|commit|改动|代码)", question, re.I):
        store.update(state, pending_info=["需要补充的信息类型"])
        return FlowResult("PENDING_INFO", f"请说明要把构建 #{number} 的什么信息补上。",
                          selected, list(state.evidence))

    commits = await _call(providers.get("commits_for_build"), number,
                          selected.get("timestamp"))
    if commits is None:
        store.update(state, status=TOOL_ERROR)
        return FlowResult(TOOL_ERROR, f"构建 #{number} 的提交查询失败，没能补充。",
                          selected, list(state.evidence))
    lines = _commit_lines(commits)
    if not lines:
        store.update(state, status=NO_COMMITS)
        return FlowResult(NO_COMMITS, f"构建 #{number} 没查到关联提交。",
                          selected, list(state.evidence))

    evidence = list(state.evidence)
    evidence.append({"id": "E3", "tool": "gitlab_commits", "source": "GitLab",
                     "subject": f"构建 #{number}",
                     "result": "关联提交：" + "；".join(lines)})
    store.update(state, evidence=evidence, pending_info=[])
    if state.status != SUCCESS or not state.constraints.get("dm_if_dependency") or not admin:
        store.update(state, status=COMMITS_REPORTED)
        return FlowResult(COMMITS_REPORTED,
                          f"构建 #{number} 关联提交 {len(lines)} 条（未私聊）。",
                          selected, evidence)

    recipient_fn = providers.get("recipient")
    recipient = (recipient_fn(user_id, sender_name) if callable(recipient_fn)
                 else sender_name) or "我"
    lines_text = "\n".join(lines)
    args = {
        "name": recipient,
        "text": f"补充：构建 #{number} 关联提交\n{lines_text}",
        "basis": {
            "condition": "是否为当前选定构建的关联提交",
            "left": {"value": "有关联提交", "evidence": "E3"},
            "right": {"value": "无关联提交", "evidence": "E1"},
            "met": True,
            "evidence": ["E1", "E2", "E3"],
        },
    }
    ctx = {"question": question, "evidence": evidence, "chat_id": chat_id,
           "sender": sender_name, "sender_id": user_id}
    verdict = validate_write_action("send_dm", args, ctx)
    if not verdict.get("ok"):
        store.update(state, status=WRITE_DENIED)
        return FlowResult(WRITE_DENIED, "提交补充未通过写操作校验，未私聊。",
                          selected, evidence)
    fp = _fingerprint(chat_id, recipient, number, "commits")
    if not store.claim_delivery(state, fp):
        store.update(state, status=DUPLICATE_BLOCKED)
        return FlowResult(DUPLICATE_BLOCKED, "该补充内容已投递过，未重复发送。",
                          selected, evidence)
    try:
        receipt = await asyncio.wait_for(
            providers["send_dm"](args), timeout=_DM_TIMEOUT)
    except (TimeoutError, Exception):
        store.mark_delivery(state, "timeout", False)
        store.update(state, status=DELIVERY_UNKNOWN)
        return FlowResult(DELIVERY_UNKNOWN,
                          "提交补充的私聊投递状态未知，未确认发送成功。",
                          selected, evidence, [args])
    ok = receipt_ok(receipt)
    store.mark_delivery(state, str(receipt or "")[:200], ok)
    status = SUCCESS if ok else DELIVERY_FAILED
    store.update(state, status=status)
    suffix = "已私聊补充提交（日志未发群里）。" if ok else "提交补充发送失败，未确认送达。"
    return FlowResult(status, f"构建 #{number}：{suffix}", selected, evidence, [args])


def default_read_providers() -> dict:
    """生产只读工具适配：Jenkins 构建列表/日志 + GitLab 提交。写工具由调用方注入。"""
    from app.runtime.pipeline_service import (
        GITLAB_TOKEN, JENKINS_BASE_URL, JENKINS_JOB, _gitlab_commits,
        _jenkins_api_json, _jenkins_log_answer,
    )

    async def list_builds(since_ms: int, until_ms: int) -> list[dict] | None:
        job = urllib.parse.quote(JENKINS_JOB, safe="")
        url = (f"{JENKINS_BASE_URL}/job/{job}/api/json"
               "?tree=allBuilds[number,result,timestamp,url]")
        info = await _jenkins_api_json(url)
        if info is None:
            return None
        builds = info.get("allBuilds") or []
        return [b for b in builds if isinstance(b, dict)
                and since_ms <= int(b.get("timestamp") or 0) <= until_ms]

    async def read_log(number: str) -> str | None:
        return await _jenkins_log_answer(str(number))

    async def commits_for_build(number: str, timestamp_ms: int | None) -> list[dict] | None:
        if not GITLAB_TOKEN:
            return None
        commits = await _gitlab_commits()
        if commits is None:
            return None
        try:
            moment = datetime.fromtimestamp(int(timestamp_ms or 0) / 1000).astimezone()
        except (TypeError, ValueError, OSError):
            return commits[:10]
        near: list[dict] = []
        for commit in commits:
            raw = str(commit.get("committed_date") or "")
            try:
                when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if abs((when.astimezone() - moment).total_seconds()) <= 6 * 3600:
                near.append(commit)
        return near[:10] or commits[:10]

    return {"list_builds": list_builds, "read_log": read_log,
            "commits_for_build": commits_for_build}


def make_recorded_providers(fixture: dict, now: datetime | None = None,
                            dm_calls: list[dict] | None = None) -> dict:
    """离线回放：工具响应全部来自记录，构建时间按团队时区相对生成。"""
    tz = ZoneInfo(os.getenv("TEAM_TIMEZONE", "Asia/Shanghai"))
    base = (now or datetime.now(tz)).astimezone(tz)

    def relative_ts(days_ago: int, hour: int) -> int:
        day = datetime(base.year, base.month, base.day, tzinfo=tz) - timedelta(days=days_ago)
        return int(day.replace(hour=hour, minute=0, second=0).timestamp() * 1000)

    builds = []
    for item in fixture.get("builds") or []:
        builds.append({
            "number": str(item.get("number") or ""),
            "result": str(item.get("result") or "FAILURE"),
            "timestamp": relative_ts(int(item.get("days_ago", 1)), int(item.get("hour", 12))),
            "url": str(item.get("url") or ""),
        })
    logs = fixture.get("logs") or {}
    commits = fixture.get("commits") or {}

    async def list_builds(since_ms: int, until_ms: int) -> list[dict]:
        return [b for b in builds if since_ms <= b["timestamp"] <= until_ms]

    async def read_log(number: str) -> str | None:
        value = logs.get(str(number))
        return None if value is None else str(value)

    async def commits_for_build(number: str, timestamp_ms: int | None) -> list[dict]:
        value = commits.get(str(number)) or []
        return value if isinstance(value, list) else []

    async def send_dm(args: dict) -> str:
        if dm_calls is not None:
            dm_calls.append(dict(args))
        receipt = fixture.get("dm_receipt", "已私聊发送成功")
        if receipt == "__TIMEOUT__":
            raise TimeoutError()
        return str(receipt)

    return {
        "list_builds": list_builds,
        "read_log": read_log,
        "commits_for_build": commits_for_build,
        "send_dm": send_dm,
        "recipient": lambda _user_id, name: name or "我",
        # 离线回放固定基准时刻，避免「昨天」窗口随真实系统日期漂移。
        "_now": base,
    }
