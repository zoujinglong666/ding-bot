# -*- coding: utf-8 -*-
"""能力注册表：一个能力 = 工具集合 + 确定性 handler + 可靠性元数据（唯一声明处）。

2026-12-22（P2，docs/ARCHITECTURE_REVIEW.md 病灶 B）：
过去新增一个能力要同时改 6 张表——

  INTENT_ROUTES（确定性 handler 路由）
  INTENT_TOOLS（工具白名单）
  FAST_PATHS（快路径）
  INTENT_DEFINITIONS（门禁元数据）
  ANSWER_COMPLETE_INTENTS / ENFORCEABLE_INTENTS（覆盖补答白名单）
  INTENT_HANDLERS（handler 注册）

每张表各维护一半、天然漂移；用户体感到的「到处是写死的规则」就是这么来的。
现在这 6 张表全部降级为本模块的**只读视图**：

  · 新增能力 = 在 CAPABILITIES 登记一条；
  · 路由 / 工具白名单 / 覆盖补答白名单 / 门禁元数据都从这一条派生；
  · 启动期 validate() 断言「注册表 ↔ 提示词示例表 ↔ 工具注册表 ↔ handler 注册表」
    四者一致，不一致直接起不来：契约缺口在启动时暴露，而不是等线上才发现。

分层（docs/ARCHITECTURE_REVIEW.md §3）：

  · 语义层（模型独占）：意图、槽位、要不要反问、answer_type。
    模型给出的意图名只是**能力标签**，用于选能力；工程不许用正则再猜一次语义。
  · 确定性层（工程独占，少而集中）：写确认(I6)、证据门禁(I4)、覆盖校验(I2)、
    权限/限流/安全。集中在 capability 的元数据里，不许散落到 handler。
  · 编排层（极薄）：取事件 → 走阶段 → 发送，不做业务判断。

模块依赖：这里只依赖标准库，不 import intent_layer / intent_contract / reply_bot，
避免循环；handler 由 reply_bot 在 import 期绑定（handler 函数在 reply_bot 里自注册）。
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Iterable

# 意图契约的受控模式集合：唯一来源在这里，intent_contract 直接引用（不反向 import，
# 避免 intent_contract ↔ capabilities 循环）。
MODES = frozenset({"answer", "execute", "clarify", "confirm", "reject"})

# 可靠性分级：答错会不会造成事实造假 / 隐私 / 越权 / 资损？
#   high/medium → 确定性层守住必填槽位（写操作、隐私导出、发送）
#   low        → 语义层决定要不要反问，工程不许硬判缺槽
RISK_HIGH = "high"
RISK_MEDIUM = "medium"
RISK_LOW = "low"
SAFETY_CRITICAL_RISKS = frozenset({RISK_HIGH, RISK_MEDIUM})


@dataclass(frozen=True)
class Capability:
    """一个能力（capability）的完整声明。

    字段含义：
      name              能力键 = 模型输出的意图标签（仅作选能力的标签，不是语义来源）
      tools             该能力可用的工具白名单（空 = 走通用规划器，不给专属工具）
      route             确定性 handler 的路由标签（空 = 没有确定性 handler）
      handler_key       INTENT_HANDLERS 里的注册名（默认与 name 相同）
      risk              可靠性分级（low/medium/high）
      required_slots    必填槽位；只在安全关键意图上由工程强制校验
      allowed_modes     该意图允许的模式；不在集合内 ⇒ 澄清
      priority          是否走统一门禁（历史 GATED_INTENTS）
      coverage_enforced 覆盖补答时是否重新取数（历史 ENFORCEABLE_INTENTS）
      fast_paths        哪些快路径**可能**由该能力触发（粗筛：能力级候选；
                        真正的准入条件在 guard，app.agent_core.fast_path_guards）
      fast_answer       意图层是否把它当「快路径可直答」（历史 _FAST_PATH_INTENTS）
      vector_route      是否允许向量路由命中后跳过意图模型直接走确定性路由。
                        依赖模型语义槽位（角色/部门/成员子集等）的路由型能力必须为 False：
                        向量示例只给意图名、给不出 slots，跳过模型必然用缺失/猜的槽位作答。
      negative_examples 契约层反例：这个能力最容易和哪个意图混淆。
                        正例与一句话说明统一来自提示词示例表
                        （app.agent_core.intent_exemplars），本模块不复制第二份。
    """

    name: str
    tools: frozenset[str] = frozenset()
    route: str = ""
    handler_key: str = ""
    risk: str = RISK_LOW
    required_slots: tuple[str, ...] = ()
    allowed_modes: frozenset[str] = MODES
    priority: bool = False
    coverage_enforced: bool = False
    fast_paths: tuple[str, ...] = ()
    fast_answer: bool = False
    vector_route: bool = True
    negative_examples: tuple[str, ...] = ()

    @property
    def handler(self) -> str:
        """handler 在 INTENT_HANDLERS 里的注册名（默认与能力键同名）。"""
        return self.handler_key or self.name

    @property
    def safety_critical(self) -> bool:
        """必填槽位是否由工程强制校验（确定性层唯一口径）。

        口径：这件事答错会不会造成事实造假 / 隐私 / 越权 / 资损？
        会 → 归确定性层（缺槽必须澄清）；不会 → 归语义层（澄清权归模型）。
        """
        return self.risk in SAFETY_CRITICAL_RISKS and bool(self.required_slots)


def _cap(name: str, tools: Iterable[str] = (), **kwargs: Any) -> Capability:
    return Capability(name=name, tools=frozenset(tools), **kwargs)


# ── 能力清单（唯一声明处）──────────────────────────────────────────────
# 新增一个能力 = 在这里加一条；路由、工具白名单、覆盖补答白名单、门禁元数据
# 全部由这一条派生，不再去改第二张表。
CAPABILITIES: dict[str, Capability] = {
    cap.name: cap for cap in (
        _cap(
            "action",
            {"send_dm", "send_group_message", "create_calendar_event", "create_todo",
             "handle_approval", "submit_leave", "trigger_build", "set_reminder",
             "memory_save", "jenkins_log", "list_approvals", "approval_detail"},
            fast_paths=("product_link", "pipeline_log", "pipeline_status", "build"),
        ),
        _cap(
            "build",
            # 2026-12-23：模型对构建类问题输出的就是 build 意图（实测 18 条边界问题：
            # 日志/排障/状态/触发命令/Jenkins 链接 11/11 全给 build；定义型问题
            # 「jenkins 是什么」「构建怎么配置」一律给 general/knowledge，从不给 build），
            # 但 build 能力原先没登记任何快路径 → 日志/状态两条确定性快路径对模型
            # 的真实意图不可达。登记后由 guard 决定是日志还是状态。
            fast_paths=("pipeline_log", "pipeline_status"),
        ),
        _cap(
            "calendar",
            {"search_calendar", "create_calendar_event", "contacts"},
        ),
        _cap(
            "chitchat",
            {"memory_search", "search_chat"},
            risk=RISK_LOW,
            priority=True,
            allowed_modes=frozenset({"answer", "execute"}),
            negative_examples=("查一下陈潘的职位", "陈潘是哪个部门的"),
        ),
        _cap(
            "code_qa",
            {"gitlab_search_code", "gitlab_tree", "gitlab_read_file"},
        ),
        _cap(
            "contact_info",
            {"contacts"},
            route="CONTACT",
            coverage_enforced=True,
            vector_route=False,
        ),
        _cap(
            "dept_members",
            {"contacts"},
            route="DEPT",
            coverage_enforced=True,
            fast_answer=True,
            vector_route=False,
        ),
        _cap(
            "document_qa",
            {"search_drive", "read_doc", "search_web", "memory_search",
             "agent_reach", "mcp"},
            route="DOC",
            coverage_enforced=True,
            vector_route=False,
            fast_paths=("product_link",),
        ),
        _cap(
            "document_send",
            {"search_drive", "read_doc", "send_group_message"},
            risk=RISK_MEDIUM,
            priority=True,
            required_slots=("doc", "target"),
            allowed_modes=frozenset({"clarify", "execute", "answer"}),
            negative_examples=("社保文档在哪", "有没有利益申报文件"),
        ),
        _cap(
            "executives",
            {"contacts"},
            route="EXEC",
            coverage_enforced=True,
            vector_route=False,
            fast_paths=("top_leader",),
        ),
        _cap(
            "general",
            {"memory_search", "search_web", "search_chat",
             "search_drive", "agent_reach"},
            fast_paths=("product_link", "group_owner", "pipeline_log", "pipeline_status",
                        "build", "top_leader"),
        ),
        _cap(
            "group_members",
            {"contacts"},
            route="GROUP-MEMBERS",
            fast_answer=True,
            vector_route=False,
            fast_paths=("group_owner",),
        ),
        _cap(
            "group_owner",
            {"contacts"},
            fast_answer=True,
        ),
        _cap("image_batch"),
        _cap("image_gen", {"render_diagram"}),
        _cap(
            "knowledge",
            {"memory_search", "search_drive", "read_doc", "search_web", "search_chat",
             "minutes", "gitlab_search_code",
             "gitlab_tree", "gitlab_read_file", "agent_reach", "mcp"},
            fast_paths=("product_link", "group_owner"),
        ),
        _cap(
            "leader",
            {"contacts"},
            route="LEADER",
            vector_route=False,
            fast_paths=("top_leader",),
        ),
        _cap(
            "leave_create",
            {"submit_leave", "list_approvals"},
            risk=RISK_HIGH,
            priority=True,
            required_slots=("leave_type", "start", "end"),
            allowed_modes=frozenset({"clarify", "execute", "confirm"}),
            negative_examples=("查看我的请假", "我的请假进度", "请假流程是什么"),
        ),
        _cap(
            "leave_query",
            {"list_approvals", "approval_detail"},
            risk=RISK_LOW,
            priority=True,
            allowed_modes=frozenset({"answer", "execute"}),
            negative_examples=("我要请假", "明天请一天病假", "帮我提交调休"),
        ),
        _cap(
            "minutes",
            {"minutes"},
        ),
        _cap("multi_task"),
        _cap(
            "person_profile",
            {"contacts", "search_chat",
             "memory_search"},
            route="PROFILE",
            risk=RISK_LOW,
            required_slots=("target_ref",),
            allowed_modes=frozenset({"clarify", "execute", "answer"}),
            fast_paths=("group_owner", "top_leader"),
            negative_examples=("根据聊天记录分析性格", "吐槽陈潘"),
        ),
        _cap(
            "redpacket",
            {"search_chat"},
            fast_answer=True,
            fast_paths=("redpacket",),
        ),
        _cap(
            "relationship",
            {"contacts"},
            route="RELATION",
            vector_route=False,
        ),
        _cap(
            "role_members",
            {"contacts"},
            route="ROLE",
            coverage_enforced=True,
            vector_route=False,
            fast_paths=("group_owner",),
        ),
        _cap(
            "self_attribute",
            {"contacts"},
            route="SELF",
            fast_answer=True,
            vector_route=False,
        ),
        _cap(
            "speaker_stats",
            {"search_chat"},
        ),
        _cap(
            "top_leader",
            {"contacts"},
            fast_answer=True,
        ),
        _cap(
            "unspoken",
            {"search_chat", "contacts"},
            fast_paths=("unspoken",),
        ),
        _cap(
            "web_search",
            {"search_web", "agent_reach", "mcp"},
        ),
        _cap(
            "whole_org",
            {"contacts"},
            fast_answer=True,
            fast_paths=("whole_org",),
        ),
        _cap(
            "work_chat_export",
            {"search_chat"},
            route="WORK-CHAT",
            vector_route=False,
            risk=RISK_MEDIUM,
            required_slots=("person", "start", "end"),
            allowed_modes=frozenset({"answer", "execute"}),
            negative_examples=("今天谁发言最多", "查一下张三的职位"),
        ),
    )
}


# 契约层的别名映射：leave_query / leave_create 都由 action 能力执行，
# document_send 由 document_qa 能力执行；原始意图名保留在 intent_raw 里，
# 用于收窄工具（查请假不能拿到 submit_leave）。
ROUTE_ALIASES: dict[str, str] = {
    "leave_query": "action",
    "leave_create": "action",
    "document_send": "document_qa",
}


# ── 派生视图（全部只读；新增能力不需要改这里）─────────────────────────
def capability(name: str) -> Capability | None:
    """按能力名取声明；未登记返回 None。"""
    return CAPABILITIES.get(str(name or ""))


def resolve_capability(raw: str) -> str:
    """把模型给出的能力名归一到已登记能力；未登记返回空串。

    P2 续（能力直出）：模型可以直接点名「要用哪个能力」，路由以能力为准，
    意图标签退为观测。只有登记在册的能力才允许进入路由——未知能力一律丢弃
    （由调用方记录冲突），绝不凭名字猜一个能力顶上。
    """
    name = str(raw or "").strip()
    return name if name in CAPABILITIES else ""


def tools_by_capability() -> dict[str, frozenset[str]]:
    """能力 → 工具白名单（INTENT_TOOLS 的来源）。"""
    return {name: cap.tools for name, cap in CAPABILITIES.items()}


def enforced_coverage_capabilities() -> frozenset[str]:
    """覆盖补答需要重新取数的能力（ENFORCEABLE_INTENTS 的来源）。"""
    return frozenset(name for name, cap in CAPABILITIES.items() if cap.coverage_enforced)


def fast_answer_capabilities() -> frozenset[str]:
    """可由确定性快路径直答的能力（意图层 route=fast_path 的来源）。"""
    return frozenset(name for name, cap in CAPABILITIES.items() if cap.fast_answer)


def fast_path_intents(path: str) -> frozenset[str]:
    """某条快路径可由哪些能力触发（FastPathSpec.intents 的来源）。"""
    return frozenset(name for name, cap in CAPABILITIES.items()
                     if path in cap.fast_paths)


def safety_critical(name: str) -> bool:
    """该能力的必填槽位是否由工程强制校验（确定性层唯一裁决点）。"""
    cap = CAPABILITIES.get(str(name or ""))
    return bool(cap and cap.safety_critical)


@dataclass(frozen=True)
class CapabilityRoute:
    """单条决策的路由契约：能力/工具/handler/覆盖/快路径/风险一处取齐。"""
    capability: str
    tools: frozenset[str] = frozenset()
    route: str = ""
    handler: str = ""
    coverage_enforced: bool = False
    fast_paths: tuple[str, ...] = ()
    fast_answer: bool = False
    safety_critical: bool = False
    intent_raw: str = ""

    @property
    def valid(self) -> bool:
        return bool(self.capability)


def resolve_route(decision: dict | None,
                  capabilities: Mapping[str, Capability] = CAPABILITIES) -> CapabilityRoute:
    """从意图/能力决策唯一解析出路由契约（能力优先，tag 退为观测）。

    capability 已登记 → 以能力为准；未登记 → 无效路由（不按 tag 猜一个能力）。
    INTENT_ROUTES / INTENT_TOOLS / ENFORCEABLE_INTENTS / _FAST_PATH_INTENTS
    都是这张契约在启动期的批量派生视图；运行时需要单条路由只读这里。
    """
    data = decision if isinstance(decision, dict) else {}
    cap_name = resolve_capability(data.get("capability") or "")
    if not cap_name and ROUTE_ALIASES.get(str(data.get("intent") or "")) in capabilities:
        cap_name = ROUTE_ALIASES[str(data.get("intent"))]
    cap = capabilities.get(cap_name)
    if cap is None:
        return CapabilityRoute(capability="")
    return CapabilityRoute(
        capability=cap_name,
        tools=cap.tools,
        route=cap.route,
        handler=cap.handler if cap.route else "",
        coverage_enforced=cap.coverage_enforced,
        fast_paths=cap.fast_paths,
        fast_answer=cap.fast_answer,
        safety_critical=cap.safety_critical,
        intent_raw=str(data.get("intent_raw") or data.get("intent") or ""),
    )


def definitions_view() -> dict[str, dict[str, Any]]:
    """能力的行为元数据视图（契约层读这份）。

    只含「谁来裁决」相关的字段：required_slots / allowed_modes / risk / priority
    与契约反例。说明与正例由提示词示例表提供（intent_exemplars），
    不在本模块复制第二份，避免两处漂移。
    """
    out: dict[str, dict[str, Any]] = {}
    for name, cap in CAPABILITIES.items():
        out[name] = {
            "negative_examples": list(cap.negative_examples),
            "required_slots": list(cap.required_slots),
            "allowed_modes": set(cap.allowed_modes),
            "risk": cap.risk,
            "priority": cap.priority,
        }
    return out


def validate(
    tool_names: Iterable[str] = (),
    allowed_intents: Iterable[str] = (),
    handler_names: Iterable[str] = (),
) -> list[str]:
    """启动期一致性校验：注册表 ↔ 示例表 ↔ 工具注册表 ↔ handler 注册表。

    返回错误列表（空 = 通过）。任何一条不一致都说明「能力声明漏写/写重」，
    必须启动即失败，不能等线上才发现（契约缺口在启动时暴露）。
    """
    errors: list[str] = []
    tools = set(tool_names)
    intents = set(allowed_intents)
    handlers = set(handler_names)

    for name, cap in CAPABILITIES.items():
        unknown = cap.tools - tools
        if unknown:
            errors.append(f"能力 {name} 声明了未注册的工具: {sorted(unknown)}")
        if cap.route and cap.handler not in handlers:
            errors.append(
                f"能力 {name} 声明了确定性路由 {cap.route}，但 handler "
                f"{cap.handler} 未在 INTENT_HANDLERS 注册")
        if cap.safety_critical and not cap.required_slots:
            errors.append(f"能力 {name} 标为安全关键却没有必填槽位")
        if cap.risk not in SAFETY_CRITICAL_RISKS and cap.risk != RISK_LOW:
            errors.append(f"能力 {name} 的 risk 取值非法: {cap.risk}")

    if intents:
        missing = sorted(intents - set(CAPABILITIES))
        if missing:
            errors.append(f"提示词示例表里的意图没有能力声明: {missing}")
        extra = sorted(set(CAPABILITIES) - intents)
        if extra:
            errors.append(f"能力声明没有登记到提示词示例表: {extra}")
    if handlers:
        # 反向校验：注册了 handler 却没在能力声明里挂路由 = 能力永远不会被调用。
        # 漏写 route 时启动即失败（2026-12-22 P2 首轮迁移就漏了 contact_info/dept_members）。
        routed = {cap.handler for cap in CAPABILITIES.values() if cap.route}
        orphans = sorted(set(handlers) - routed)
        if orphans:
            errors.append(f"handler 已注册但没有能力路由，能力永远不会被调用: {orphans}")
    return errors
