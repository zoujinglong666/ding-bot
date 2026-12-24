# -*- coding: utf-8 -*-
"""200 字符核心 + 代码派生契约：能力/工具直出的唯一装配与校验点。

2026-12-24（用户方案落地）：
  1. 工具选择与参数 → 从 TOOL_REGISTRY 生成目录（desc/required/type/aliases/slot），
     模型按契约直接输出 tool + params；
  2. 结构化字段 → 从 OUTPUT_FIELDS 常量生成输出 schema，不手写进提示词；
  3. 32 个 tag + 195 条示例退为观测与向量召回素材，路由以 capability/tool 为准；
  4. 模型分不出的消歧仍由 fast_path_guards / chat_evidence_need 承担，
     本模块不注入任何领域词表或问法规则。

本模块只依赖标准库与纯声明，不 import reply_bot，避免循环；
输入由调用方注入（tool_registry / capabilities / allowed_names），便于影子评测。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.agent_core.capabilities import CAPABILITIES, resolve_capability
from app.agent_core.common.words import EXEC_TITLE_INCLUDE

# 静态系统提示词核心（≤200 字符）：只讲职责与不变量，不讲工具/标签/消歧规则。
CORE_PROMPT = (
    "你是群助手。一条消息里的多个诉求都要覆盖；先按工具契约选工具取证，"
    "事实只能来自工具结果，查不到就如实说，不编造；公开可查的信息不反问用户；"
    "只输出合法 JSON；写操作由系统挂起确认，不要自称已执行。"
)

# 输出 schema 的唯一声明处：由代码常量生成提示词片段，不再手写规则 1–20。
OUTPUT_FIELDS: tuple[tuple[str, str], ...] = (
    ("capability", "string:要用的能力名"),
    ("tool", "string:要调用的工具名，无则省略"),
    ("params", "object:按工具契约填写的参数"),
    ("content_need", "string:count|transcript|summary|creative|none"),
    ("answer_shape", "string:list|count|text|profile|action"),
    ("sub_questions", "array:多个独立诉求按原文顺序"),
    ("evidence", "array:逐字引用原文支撑判断"),
    ("need_clarify", "bool:仅关键私有槽位无法推出时"),
    ("clarify_question", "string:只问一个点"),
)


@dataclass(frozen=True)
class ToolDecision:
    """模型 tool/params 决策经契约校验后的结果。"""
    capability: str
    tool: str
    params: dict[str, Any]
    requires_confirmation: bool
    issues: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.issues


def build_output_schema(fields: Iterable[tuple[str, str]] = OUTPUT_FIELDS) -> str:
    """从 OUTPUT_FIELDS 常量生成输出 schema（唯一口径）。"""
    lines = ["{" + ",".join(f'"{name}":{desc}' for name, desc in fields) + "}"]
    return "\n".join(lines)


def build_tool_catalog(registry: Mapping[str, dict], allowed_names: Iterable[str]) -> str:
    """从 TOOL_REGISTRY 契约生成工具目录：名称 + desc + 必填/类型/槽位绑定。"""
    lines: list[str] = []
    for name in sorted(set(allowed_names) & set(registry)):
        spec = registry.get(name) or {}
        params = spec.get("params") or {}
        required = [p for p, rule in params.items() if isinstance(rule, dict) and rule.get("required")]
        slots = [f"{p}={rule['slot']}" for p, rule in params.items()
                 if isinstance(rule, dict) and rule.get("slot")]
        meta = ", ".join(x for x in (
            f"必填:{','.join(required)}" if required else "",
            f"槽位:{','.join(slots)}" if slots else "",
            "需确认" if spec.get("requires_confirmation") else "",
        ) if x)
        desc = str(spec.get("desc") or "").strip()
        lines.append(f"- {name}: {desc}" + (f" [{meta}]" if meta else ""))
    return "\n".join(lines)


def build_capability_index(capabilities: Mapping[str, Any] = CAPABILITIES) -> str:
    """能力 → 工具集合，派生自 CAPABILITIES，不复制 32 个标签描述。"""
    return "\n".join(
        f"- {name}: {','.join(sorted(cap.tools)) or '(通用规划)'}"
        for name, cap in sorted(capabilities.items()))


def build_compact_prompt(registry: Mapping[str, dict],
                         allowed_names: Iterable[str],
                         capabilities: Mapping[str, Any] = CAPABILITIES) -> str:
    """200 字符核心 + 代码派生契约（工具目录 / 能力索引 / 输出 schema）。"""
    return "\n\n".join((
        CORE_PROMPT,
        "<tools>\n" + build_tool_catalog(registry, allowed_names) + "\n</tools>",
        "<capabilities>\n" + build_capability_index(capabilities) + "\n</capabilities>",
        "<output>\n" + build_output_schema() + "\n</output>",
    ))


def validate_tool_decision(decision: dict | None,
                           registry: Mapping[str, Any],
                           capabilities: Mapping[str, Any] = CAPABILITIES) -> ToolDecision:
    """能力/工具直出的唯一校验点：能力登记、工具白名单、参数契约、写确认标记。

    不执行任何工具；写操作只返回 requires_confirmation=True，由 pending_action 挂起。
    """
    data = decision if isinstance(decision, dict) else {}
    issues: list[str] = []
    cap_name = resolve_capability(data.get("capability") or "")
    if data.get("capability") and not cap_name:
        issues.append(f"未登记能力：{data.get('capability')}")
    cap = capabilities.get(cap_name)
    tool = str(data.get("tool") or "").strip()
    params: dict[str, Any] = {}
    confirm = False
    if tool:
        spec = registry.get(tool)
        if not spec:
            issues.append(f"未登记工具：{tool}")
        else:
            if cap and tool not in cap.tools:
                issues.append(f"工具 {tool} 不在能力 {cap_name} 白名单")
            if hasattr(registry, "validate_params"):
                ok, err, params = registry.validate_params(tool, data.get("params") or {})
                if not ok:
                    issues.append(err)
            else:
                params = dict(data.get("params") or {})
            confirm = bool(spec.get("requires_confirmation"))
    return ToolDecision(capability=cap_name, tool=tool, params=params,
                        requires_confirmation=confirm, issues=tuple(issues))


def capability_from_tool_call(decision: dict | None,
                              capabilities: Mapping[str, Any] = CAPABILITIES) -> str:
    """从「模型自主输出的工具调用」派生细粒度能力（唯一归属点）。

    同源能力共享工具集（如 role_members / dept_members / executives 都走
    contacts 工具），只靠工具目录无法区分。
    模型按契约直接给 tool + params（含 scope/槽位），这里用结构化参数唯一派生能力；
    不猜、不读问题文本、不新增问法正则。无法归一时返回空串，交回原标签/规划器。
    """
    data = decision if isinstance(decision, dict) else {}
    tool = str(data.get("tool") or "").strip()
    if not tool:
        return ""
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    ctx = {**slots, **params}
    content_need = str(ctx.get("content_need") or "").strip().lower()

    if tool == "contacts":
        scope = str(ctx.get("scope") or "").strip().lower()
        if scope == "group":
            name = "group_members"
        elif str(ctx.get("role") or "").strip():
            name = "role_members"
        elif str(ctx.get("dept") or "").strip():
            name = "dept_members"
        elif any(str(t) in " ".join(map(str, ctx.get("criteria_include") or []))
                 for t in EXEC_TITLE_INCLUDE):
            name = "executives"
        elif str(ctx.get("relation") or "").strip() and str(ctx.get("target_ref") or "").strip():
            name = ("leader" if str(ctx.get("target_ref") or "").strip() in ("我", "本人")
                    else "relationship")
        elif str(ctx.get("contact_field") or "").strip() or "phone" in params:
            name = "contact_info"
        elif str(ctx.get("target_type") or "").strip() == "group":
            name = "group_members"
        else:
            name = "person_profile"
    elif tool == "search_chat":
        if content_need == "count" or ctx.get("mode") == "count":
            name = "unspoken" if ctx.get("mode") == "unspoken" else "speaker_stats"
        elif content_need in ("summary", "transcript", "creative"):
            name = "knowledge"
        else:
            name = "speaker_stats" if str(ctx.get("answer_shape") or "") == "count" else "knowledge"
    elif tool in ("search_drive", "read_doc"):
        name = "document_send" if str(ctx.get("target") or "").strip() in ("群", "本群", "这里") \
            else "document_qa"
    elif tool in ("send_dm", "send_group_message", "create_calendar_event",
                  "create_todo", "submit_leave", "set_reminder", "trigger_build", "jenkins_log"):
        name = "action"
    elif tool in ("search_calendar",):
        name = "calendar"
    elif tool == "minutes":
        name = "minutes"
    elif tool in ("search_web", "agent_reach", "fetch_url", "mcp"):
        name = "web_search"
    elif tool in ("gitlab_search_code", "gitlab_tree", "gitlab_read_file"):
        name = "code_qa"
    else:
        return ""
    return name if name in capabilities else ""
