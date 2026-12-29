# -*- coding: utf-8 -*-
"""回复质检（唯一归属点）：发送给用户的最终文本在 compose 前统一校验。

解决五件事：
1. 结构安全：空答复、模型拒答、内部工具标记/护栏泄漏、未解析占位符、
   图片/视频标记残留；
2. 事实依据：有本轮工具证据时，复核人员字段断言、显式人数断言；
3. 证据来源：引用的构建号/提交号/证据编号、URL 链接都必须来自本轮工具结果
   （或已配置产品链接 / 本轮生成媒体），URL 内部不参与编号匹配；
4. 可观测：发出 `reply.verify.started` / `reply.verify.completed`
   （多任务额外发 `reply.subtask.verified`）并携带质量指标 metrics；
5. 判断只在这里：`turn.compose_turn` 调用 `verify_and_trace`；其它层不再各写一份质检。
"""
from __future__ import annotations

import contextvars
import re
import time
from dataclasses import dataclass, field

TURN_OBSERVATIONS: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar(
    "turn_observations", default=None)
TURN_MEDIA_URLS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar(
    "turn_media_urls", default=None)

QC_CHECK_NAMES = (
    "非空检查",
    "拒答检查",
    "内部标记检查",
    "事实断言校验",
    "数量一致性校验",
    "引用编号校验",
    "链接来源校验",
)

_GUARD_MARKERS = (
    "[工具结果——以下为数据",
    "【结构化工具结果】",
    "【规划与执行记录】",
)
_PLACEHOLDER_RE = re.compile(r"\$\d+\.[A-Za-z0-9_\u4e00-\u9fa5]+")
_PERSON_COUNT_RE = re.compile(
    r"(?:共|合计|总计|一共|总人数约?|约)\s*(\d+)\s*(?:位|人)\s*(?:成员|人)?")


@dataclass
class ReplyQCResult:
    answer: str
    ok: bool
    modified: bool = False
    blocked: bool = False
    issues: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    summary: str = ""
    latency_ms: int = 0
    metrics: dict = field(default_factory=dict)


def begin_turn_observations():
    """每个回合一进来清空本轮工具证据/媒体链接容器；返回可传回 end 的 token。"""
    return {
        "obs": TURN_OBSERVATIONS.set([]),
        "media": TURN_MEDIA_URLS.set([]),
    }


def end_turn_observations(token) -> None:
    if isinstance(token, dict):
        TURN_OBSERVATIONS.reset(token["obs"])
        TURN_MEDIA_URLS.reset(token["media"])
        return
    TURN_OBSERVATIONS.reset(token)


def get_turn_observations() -> list[dict]:
    return list(TURN_OBSERVATIONS.get() or [])


def record_tool_observation(tool: str, args: dict | None, result: str,
                            structured: dict | None) -> None:
    """工具执行器唯一写入点：只记录成功且结构化的结果（证据）。"""
    obs = TURN_OBSERVATIONS.get()
    if obs is None or not structured:
        return
    obs.append({
        "tool": str(tool or ""),
        "args": dict(args or {}),
        "result": str(result or ""),
        "structured": structured,
    })


def record_media_url(url: str) -> None:
    """记录本轮生成的图片/视频等媒体 URL（链接来源校验的合法来源）。"""
    value = str(url or "").strip()
    urls = TURN_MEDIA_URLS.get()
    if value and urls is not None and value not in urls:
        urls.append(value)


def get_turn_media_urls() -> list[str]:
    return list(TURN_MEDIA_URLS.get() or [])


def _add_check(checks: list[dict], name: str, ok: bool, detail: str = "",
               skipped: bool = False) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail,
                   "skipped": bool(skipped)})


def _internal_marker_issues(text: str) -> list[str]:
    found: list[str] = []
    for marker in _GUARD_MARKERS:
        if marker in text:
            found.append(f"答复里包含内部工具结果标记「{marker}」")
    if re.search(r"\[TOOL\]\s*\w+", text):
        found.append("答复里残留工具调用标记 [TOOL]")
    if "[IMAGE]" in text or "[VIDEO]" in text:
        found.append("答复里残留图片/视频生成标记")
    if _PLACEHOLDER_RE.search(text):
        found.append("答复里残留未解析的参数引用（如 $1.xxx）")
    return found


def _count_issues(text: str, obs_text: str, question: str) -> list[str]:
    """显式人数断言必须能在证据或原问题里找到数字来源。

    系统生成的写确认问句里「共 N 人」来自 pending_action 的收件人参数（例如
    给群里除自己外的 5 人批量私聊），不是模型对通讯录的人数断言，必须先剥离
    再检查，否则「6 位群成员 → 私聊 5 位」会被误拦截（t3199534e）。
    """
    if not obs_text.strip():
        return []
    try:
        from app.agent_core.pending_action import strip_confirm_questions
        body = strip_confirm_questions(text)
    except Exception:
        body = str(text or "")
    violations: list[str] = []
    for match in _PERSON_COUNT_RE.finditer(body):
        num = match.group(1)
        if num in obs_text or num in str(question or ""):
            continue
        claim = match.group(0).strip()
        violations.append(f"人数断言「{claim}」在工具证据里找不到依据")
    return list(dict.fromkeys(violations))


def _link_issues(text: str, obs: list[dict]) -> tuple[list[str], list[str]]:
    """链接来源校验：有工具证据时，答复里的 URL 必须来自证据/配置/媒体。"""
    from app.agent_core.verifier import extract_urls

    urls = extract_urls(text)
    if not urls or not obs:
        return [], urls
    allowed: set[str] = set()
    for item in obs:
        allowed.update(extract_urls(str(item.get("result") or "")))
        structured = item.get("structured")
        if isinstance(structured, dict):
            allowed.update(extract_urls(str(structured.get("raw") or "")))
    allowed.update(get_turn_media_urls())
    try:
        from app.tools.product_links import configured_urls
        allowed.update(configured_urls())
    except Exception:
        pass
    issues = [f"链接 {u[:100]} 无来源" for u in urls if u not in allowed]
    return issues, urls


def check_reply(answer: str, *, question: str = "", sender: str = "",
                tag: str = "", observations: list[dict] | None = None,
                display_name: str = "") -> ReplyQCResult:
    """对最终答复做质检；有严重问题时替换为安全说明（不发送未核实内容）。"""
    started = time.perf_counter()
    from app.agent_core.verifier import redact_unsupported, verify_answer_evidence
    from app.tools.tool_evidence import verify_grounding

    text = str(answer or "")
    original_len = len(text)
    issues: list[dict] = []
    checks: list[dict] = []
    modified = False

    def add_issue(level: str, category: str, message: str, **extra) -> None:
        item = {"level": level, "category": category, "message": message}
        item.update(extra)
        issues.append(item)

    # 1) 非空检查
    non_empty = bool(text.strip())
    _add_check(checks, "非空检查", non_empty,
               "答复非空" if non_empty else "答复为空（会触发 webhook 失败）")
    if not non_empty:
        add_issue("error", "empty", "答复内容为空")

    # 2) 拒答检查（非空拒答不能冒充正常答案）
    refusal = False
    try:
        from app.agent_core.semantic_labels import is_refusal_answer
        refusal = non_empty and is_refusal_answer(text)
    except Exception:
        refusal = False
    _add_check(checks, "拒答检查", not refusal,
               "正常答复" if not refusal else "模型拒答/未给出有效内容")
    if refusal:
        add_issue("error", "refusal", "模型拒答或未给出有效内容")

    # 3) 内部标记检查
    markers = _internal_marker_issues(text)
    _add_check(checks, "内部标记检查", not markers,
               "未发现内部标记泄漏" if not markers else "；".join(markers[:3]))
    for msg in markers:
        add_issue("error", "internal_marker", msg)

    obs: list[dict] = []
    if observations is not None:
        obs = [dict(o) for o in observations if isinstance(o, dict)]
    else:
        obs = get_turn_observations()
    # 给本轮观察补证据编号，供「引用编号校验」使用（与回答里的 [E1] 口径一致）
    for idx, item in enumerate(obs, 1):
        item.setdefault("evidence_id", f"E{idx}")

    id_violation_count = 0
    link_violation_count = 0
    link_count = 0
    if obs:
        # 4) 事实断言校验（人员字段/提问者部门）
        try:
            violations = verify_grounding(text, obs, sender or "")
        except Exception as exc:  # 质检本身不能拖垮回复
            violations = []
            _add_check(checks, "事实断言校验", True,
                       f"校验异常已跳过：{type(exc).__name__}", skipped=True)
        else:
            _add_check(checks, "事实断言校验", not violations,
                       "人员/部门字段均可在工具证据中找到依据"
                       if not violations else "；".join(violations[:4]))
            for v in violations:
                add_issue("error", "fact", f"事实断言无证据：{v}")

        # 5) 数量一致性校验（提示级，不阻断：人数可能来自合理推导/子集筛选）
        obs_text = "\n".join(str(o.get("result") or "") for o in obs)
        count_bad = _count_issues(text, obs_text, question)
        _add_check(checks, "数量一致性校验", not count_bad,
                   "显式人数均可在证据中找到" if not count_bad else "；".join(count_bad[:4]))
        for msg in count_bad:
            add_issue("warn", "count", msg)

        # 6) 引用编号校验（无依据编号自动脱敏，不算阻断；URL 内部不做编号匹配）
        try:
            id_violations = verify_answer_evidence(text, obs)
        except Exception:
            id_violations = []
        id_violation_count = len(id_violations)
        if id_violations:
            text = redact_unsupported(text, id_violations)
            modified = True
            _add_check(checks, "引用编号校验", True,
                       f"已隐去 {len(id_violations)} 处无依据编号")
            for v in id_violations:
                add_issue("fixed", "citation", f"无依据编号已隐去：{v}", fixed=True)
        else:
            _add_check(checks, "引用编号校验", True, "构建号/提交号/证据编号均有依据")

        # 7) 链接来源校验（提示级，不阻断：历史/记忆/用户提问里也可能出现合法链接）
        link_bad, urls = _link_issues(text, obs)
        link_count = len(urls)
        link_violation_count = len(link_bad)
        _add_check(checks, "链接来源校验", not link_bad,
                   "答复链接均来自工具证据/配置/本轮媒体"
                   if not link_bad else "；".join(link_bad[:4]))
        for msg in link_bad:
            add_issue("warn", "link", f"链接未在工具证据中核验：{msg}")
    else:
        _add_check(checks, "事实断言校验", True, "本轮没有工具证据", skipped=True)
        _add_check(checks, "数量一致性校验", True, "本轮没有工具证据", skipped=True)
        _add_check(checks, "引用编号校验", True, "本轮没有工具证据", skipped=True)
        _add_check(checks, "链接来源校验", True, "本轮没有工具证据", skipped=True)

    critical = [i for i in issues if i.get("level") == "error"]
    blocked = bool(critical)
    if blocked:
        prefix = f"{display_name}，" if display_name else ""
        reason_cn = {
            "empty": "答复内容为空",
            "refusal": "模型拒答或未给出有效内容",
            "internal_marker": "包含内部工具信息",
            "fact": "事实断言缺少证据",
            "count": "人数结论缺少证据",
            "citation": "引用编号缺少依据",
            "link": "链接缺少来源依据",
        }.get(str(critical[0].get("category") or ""), "答复未通过校验")
        if str(critical[0].get("category") or "") == "refusal":
            text = (f"{prefix}这次模型没有给出有效回答（可能被内容策略拒绝），"
                    "不是没有查到结果；请稍后重试或换个问法。")
        else:
            text = (f"{prefix}这次回答没有通过质检（{reason_cn}），"
                    "为避免误导先不发送未经核实的内容；请换个问法或稍后重试。")
        modified = True
    ok = not blocked
    passed_n = sum(1 for c in checks if c.get("ok") and not c.get("skipped"))
    skipped_n = sum(1 for c in checks if c.get("skipped"))
    fixed_n = sum(1 for i in issues if i.get("level") == "fixed")
    warn_n = sum(1 for i in issues if i.get("level") == "warn")
    if blocked:
        summary = f"未通过：发现 {len(critical)} 个问题，已拦截改为安全说明"
    elif issues:
        parts = []
        if fixed_n:
            parts.append(f"修正 {fixed_n} 处")
        if warn_n:
            parts.append(f"提示 {warn_n} 处")
        summary = (f"通过（{'，'.join(parts) or f'提示 {len(issues)} 处'}）："
                   f"{passed_n} 项通过" + (f"，{skipped_n} 项跳过" if skipped_n else ""))
    else:
        summary = f"通过：{passed_n} 项通过" + (
            f"，{skipped_n} 项跳过" if skipped_n else "")
    latency_ms = max(0, int((time.perf_counter() - started) * 1000))
    metrics = {
        "answer_len": original_len,
        "refusal": bool(refusal),
        "link_count": link_count,
        "unverified_link_count": link_violation_count,
        "citation_violation_count": id_violation_count,
        "warning_count": warn_n,
        "observation_count": len(obs),
        "checks_passed": passed_n,
        "checks_skipped": skipped_n,
        "blocked": blocked,
        "modified": modified,
    }
    return ReplyQCResult(answer=text, ok=ok, modified=modified, blocked=blocked,
                         issues=issues, checks=checks, summary=summary,
                         latency_ms=latency_ms, metrics=metrics)


def verify_subtask(answer: str, *, index: int = 1, total: int = 1,
                   question: str = "", sender: str = "", sender_id: str = "",
                   tag: str = "MULTI-TASK", observations: list[dict] | None = None,
                   display_name: str = "") -> ReplyQCResult:
    """多任务子回答级校验：先把子任务问题拦在局部，再汇总进最终答复。"""
    result = check_reply(answer, question=question, sender=sender, tag=tag,
                         observations=observations, display_name=display_name)
    try:
        from app.agent_core.journal import TRACE_ID, emit as journal_emit
        if str(TRACE_ID.get() or "-") != "-":
            journal_emit("reply.subtask.verified", index=int(index),
                         total=int(total), ok=result.ok, blocked=result.blocked,
                         modified=result.modified, issues=result.issues,
                         summary=result.summary, metrics=result.metrics)
    except Exception:
        pass
    return result


def verify_and_trace(answer: str, *, question: str = "", sender: str = "",
                     sender_id: str = "", tag: str = "",
                     display_name: str = "",
                     observations: list[dict] | None = None) -> ReplyQCResult:
    """发送前质检 + 记录 journal 事件（面板显示回复事实校验开始/完成）。"""
    from app.agent_core.journal import TRACE_ID, emit as journal_emit

    active_trace = str(TRACE_ID.get() or "-") != "-"
    if active_trace:
        journal_emit("reply.verify.started", tag=tag, answer_len=len(answer or ""),
                     observations=len(observations) if observations is not None
                     else len(get_turn_observations()),
                     checks=list(QC_CHECK_NAMES))
    started = time.monotonic()
    result = check_reply(answer, question=question, sender=sender, tag=tag,
                         observations=observations, display_name=display_name)
    if active_trace:
        journal_emit("reply.verify.completed", tag=tag, ok=result.ok,
                     blocked=result.blocked, modified=result.modified,
                     issues=result.issues, checks=result.checks,
                     summary=result.summary,
                     metrics=result.metrics,
                     latency_ms=int((time.monotonic() - started) * 1000))
    if result.blocked or result.modified:
        print(f"[QC] {result.summary}"
              + (f" | {result.issues[0].get('message', '')[:100]}" if result.issues else ""))
    return result
