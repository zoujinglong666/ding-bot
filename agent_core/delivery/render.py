# -*- coding: utf-8 -*-
"""投递层渲染：只消费上游结构化结果，不解释用户意图。"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Callable

IMAGE_TAG = "[IMAGE]"


def format_recall_notice(
    body: dict,
    content: str,
    display_name: Callable[[str], str],
    fmt_event_time: Callable[[Any], str],
    recall_show_content: bool,
) -> str:
    raw_recaller = str(body.get("recaller") or "").strip()
    raw_sender = str(body.get("sender") or "").strip()
    recaller = display_name(raw_recaller) if raw_recaller else ""
    sender = display_name(raw_sender) if raw_sender else ""
    when = str(body.get("recall_time") or "").strip() or fmt_event_time(
        body.get("event_time") or body.get("timestamp"))
    lines = ["⚠️ 撤回提醒",
             f"撤回人：{recaller or '未知'}",
             f"原发送人：{sender or '未知'}",
             f"时间：{when or '未知'}"]
    if content:
        one_line = re.sub(r"\s+", " ", content).strip()[:300]
        lines.append(f"原内容：{one_line}")
    elif recall_show_content:
        lines.append("原内容：（已撤回，无法回查）")
    return "\n".join(lines)


def render_profile_answer(
    target: str, obs: str, question: str, sender: str, ctx: dict,
) -> str:
    kv_line = ctx["kv_line"]
    strip_uid = ctx["strip_uid"]
    name = kv_line(obs, "姓名") or target
    title = kv_line(obs, "职位")
    dept = kv_line(obs, "部门")
    role = kv_line(obs, "角色")
    leader = kv_line(obs, "直属主管")
    org = kv_line(obs, "组织")
    lines = [name]
    if title:
        lines.append(f"- 职位：{title}")
    if dept:
        lines.append(f"- 部门：{dept}")
    if role:
        lines.append(f"- 角色：{role}")
    if leader:
        lines.append(f"- 直属主管：{strip_uid(leader)}")
    if org:
        lines.append(f"- 组织：{org}")
    if re.search(r"是不是(?:老板|领导|主管|负责人|高管|高层|管理层)|"
                 r"是(?:老板|领导|主管|负责人|高管|高层|管理层)吗", question):
        head = title + " " + role
        if re.search(r"高管|高层|管理层", question):
            if ctx["title_is_executive"](title):
                lines.append("- 结论：按通讯录职位口径，属于高管/管理层。")
            else:
                lines.append("- 结论：按通讯录职位口径，不属于高管。")
        elif ctx["title_is_top"](title):
            lines.append("- 结论：属于公司最高管理层，可以理解为「老板」。")
        elif (any(k in head for k in ("主管", "负责人", "总监", "经理", "组长", "管理员"))
              and not any(k in head for k in ("助理", "秘书"))):
            lines.append("- 结论：从通讯录看属于中层管理/负责人，但不是公司最高层「老板」。")
        else:
            lines.append("- 结论：从通讯录的职位/角色看，不属于管理层。")
    return f"{ctx['display_name'](sender)}，\n" + "\n".join(lines)


def grounded_fallback(question: str, observations: list[dict], sender: str, ctx: dict) -> str:
    if ctx["self_leader_re"].search(question or ""):
        for o in observations:
            res = ctx["strip_guard"](str(o.get("result") or ""))
            if ctx["kv_line"](res, "姓名"):
                return ctx["render_leader_answer"]("你", True, res)
    m_leader = ctx["other_leader_re"].search(question or "")
    if m_leader and ctx["plausible_person_name"](m_leader.group(1).strip()):
        target = m_leader.group(1).strip()
        for o in observations:
            res = ctx["strip_guard"](str(o.get("result") or ""))
            if target in ctx["kv_line"](res, "姓名"):
                return ctx["render_leader_answer"](target, False, res)
    m = ctx["profile_re"].search(question or "")
    target = m.group(1).strip() if m else ""
    if not target or not ctx["plausible_person_name"](target):
        return ""
    for o in observations:
        res = ctx["strip_guard"](str(o.get("result") or ""))
        name = ctx["kv_line"](res, "姓名")
        if name and target in name:
            return render_profile_answer(target, res, question, sender, ctx)
    return ""


def split_image_answer(answer: str, image_tag: str = IMAGE_TAG) -> tuple[str, str, str]:
    before, rest = str(answer or "").split(image_tag, 1)
    lines = rest.splitlines()
    prompt = lines[0].strip() if lines else ""
    return before.strip(), prompt, "\n".join(lines[1:]).strip()


def clean_image_prompts(slots: dict) -> list[str]:
    raw = slots.get("prompts") if isinstance(slots, dict) else None
    if not isinstance(raw, list):
        return []
    return [str(p).strip()[:240] for p in raw
            if isinstance(p, str) and p.strip()][:4]


async def ensure_answer_complete(
    chat_id: str, sender: str, question: str, answer: str, intent: dict,
    verify_task_completion: Callable, fallback_sub_questions: Callable,
    handler_map: dict, sender_id: str = "", deadline: float | None = None,
    on_gap: Callable | None = None,
) -> str:
    enforceable = {"dept_members", "role_members", "executives",
                   "document_qa", "contact_info"}
    it = (intent or {}).get("intent", "")
    subs = (intent or {}).get("sub_questions") or fallback_sub_questions(question)
    if not subs:
        return answer
    missing = verify_task_completion(answer, subs)
    if not missing:
        return answer
    multi = bool(re.search(r"(以及|还有|并且|同时|顺便|另外|；|;)", question or ""))
    if it not in enforceable and not (len(subs) >= 2 and multi):
        return answer
    if it == "contact_info" and re.search(r"私聊|私信|单独发你", answer or ""):
        return answer
    handler = handler_map.get(it)
    if handler:
        need_shape = "list" if any(sq.get("answer_type") == "list" for sq in missing) else "text"
        slots = dict((intent or {}).get("slots") or {})
        slots["answer_shape"] = need_shape
        try:
            extra = await handler(chat_id, sender, question, deadline, sender_id, slots=slots)
        except Exception as e:
            print(f"[VERIFY] 补答失败: {e}")
            extra = None
        if (extra and str(extra).strip()
                and len(verify_task_completion(extra, subs))
                < len(verify_task_completion(answer, subs))):
            answer = extra
    remaining = verify_task_completion(answer, subs)
    if remaining:
        notices = "、".join(f"「{sq.get('text', '')[:24]}」" for sq in remaining)
        # I2 的可观测性必须保留，但「已给出实质答案」时不再往用户回答里塞免责声明：
        # 那会污染本来正确的答案（「公司老板是谁」给出人名后又被说没拿到信息）。
        if on_gap is not None:
            try:
                on_gap(remaining, answer)
            except Exception as e:
                print(f"[COVERAGE] 缺口记录失败: {e}")
        print(f"[COVERAGE] 未覆盖 {notices}")
        substantive = len(str(answer or "").strip()) >= 8
        if not substantive:
            answer = (str(answer).rstrip()
                      + f"\n\n（你问的{notices}我暂时没拿到可靠信息，先如实说明，不编造。）")
    return answer
