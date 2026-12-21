# -*- coding: utf-8 -*-
"""智能意图层：在 LLM 分类后、快路径前做范围/冲突裁决。

设计说明见 PROJECT_GUIDE.md §4.2。本模块只做确定性裁决，默认不额外调用模型；
只有无法裁决时才把 need_clarify 交给上层处理。
"""
import os
import re
from dataclasses import dataclass, field

from app.agent_core.planning.plan import self_dept_span

SCOPES = {"self", "group", "dept", "org", "external", "unknown"}

_GROUP_CUES = re.compile(r"(本群|当前群|群里|群内|群成员|这个群|咱们群|本群成员)")
_ORG_CUES = re.compile(
    r"(全集团|全公司|全员|整个集团|整个公司|集团全体|我们公司|咱们公司|我们集团|咱们集团|本公司|"
    r"(?:集团|公司)(?:里|内|中))")
# 裸「公司/集团 + 人数/名单」也是全组织口径（「帮我查一下公司有多少人」）。
# 不写进 _ORG_CUES 是为了避免把「公司文档在哪」之类的句子也判成 org。
_BARE_ORG_RE = re.compile(
    r"(公司|集团).{0,8}(多少人|几个人|几人|多少号人|人数|全员名单|有谁|"
    r"谁(?:发言|说话|最活跃))")
# 只认「明确指向提问者本人」的措辞。
# 裸「我」会把「我们公司有多少人」「帮我查一下公司多少人」判成 scope=self，
# 覆盖模型/向量层给出的 org，导致路由正确却被强制澄清（实测复现）。
# 「我们/帮我/我帮」等是动作或群体主语，不指向本人，一律不算 self。
_SELF_CUES = re.compile(r"(我的|本人|我自己|我本人|我自己本人)")
_SELF_NEGATIVE = re.compile(r"(我们|帮我|我帮|给我|我看看|我查|我想|我要|我先)")
# 具体部门不再枚举：以组织名后缀识别（部/中心/组/科/室），真实名称由组织树校验。
_NAMED_DEPT_RE = re.compile(
    r"[\u4e00-\u9fa5A-Za-z0-9·（）()\-_/]{2,40}?(?:部|部门|中心|组|科|室)")
# 外部话题线索：只收明确的联网/公开信息主题。
# 「搜索」本身不能算——「搜索群里的红包记录」仍是内部群聊查询。
_EXTERNAL_CUES = re.compile(
    r"(网上|联网|上网|百度|谷歌|google|bing|天气|股价|汇率|新闻|最新政策|赛事)", re.I)
# 明确拒绝联网优先于话题词：「别在网上查，告诉我报销流程」仍是内部知识问题。
_EXTERNAL_NEGATED_RE = re.compile(
    r"(不要|不用|无需|别|禁止)\s*(再|去|在)?\s*(网上|联网|上网|百度|谷歌|网络搜索)", re.I)


def has_external_scope(question: str) -> bool:
    """唯一口径：问题原文是否明确指向联网/公开信息（含否定豁免）。"""
    q = question or ""
    if _EXTERNAL_NEGATED_RE.search(q):
        return False
    return bool(_EXTERNAL_CUES.search(q))

_INTENT_SCOPE = {
    "group_members": "group",
    "whole_org": "org",
    "dept_members": "dept",
    "unspoken": "group",
    "speaker_stats": "group",
    "redpacket": "group",
    "group_owner": "group",
    "top_leader": "org",
    "self_attribute": "self",
    "web_search": "external",
}

# 允许在外部范围工作的意图；其余意图遇到外部话题统一交回 web_search。
_EXTERNAL_CAPABLE_INTENTS = frozenset({
    "web_search", "document_qa", "knowledge", "code_qa",
})
# 复合意图没有「整体范围」：每个子问题各自有范围，由子任务路由裁决。
# 若拿整句 scope 改写（2026-12-16「采购文档+深圳天气+私聊梁家存」整句被判
# external），multi_task 会被压成单个 web_search，三个子问题连同各自该走的
# 工具（search_drive / search_web / send_dm）一起丢失。
_COMPOSITE_INTENTS = frozenset({"multi_task"})
_HEADCOUNT_INTENTS = frozenset({"group_members", "whole_org", "dept_members"})

# 意图 → 工具白名单的唯一映射（原 agent_intent.INTENT_TOOLS 与这里的私有副本已合并）。
# 值统一为 frozenset：调用方只读，避免某处就地修改污染其它轮次。
INTENT_TOOLS: dict[str, frozenset[str]] = {k: frozenset(v) for k, v in {
    "action": {"send_dm", "send_group_message", "create_calendar_event", "create_todo",
               "handle_approval", "submit_leave", "trigger_build", "set_reminder",
               "memory_save", "jenkins_log", "list_approvals", "approval_detail"},
    "calendar": {"search_calendar", "create_calendar_event", "search_contact"},
    "contact_info": {"search_contact", "user_detail", "list_group_members"},
    "work_chat_export": {"search_chat"},
    "person_profile": {"search_contact", "user_detail", "list_group_members",
                       "search_chat", "read_message_thread", "memory_search"},
    "role_members": {"search_contact", "list_group_members"},
    "dept_members": {"search_contact", "list_group_members"},
    "group_members": {"list_group_members"},
    "whole_org": {"search_contact", "list_group_members"},
    "speaker_stats": {"search_chat"},
    "unspoken": {"search_chat", "list_group_members"},
    "redpacket": {"search_chat"},
    "group_owner": {"list_group_members"},
    "top_leader": {"search_contact", "user_detail"},
    "executives": {"search_contact", "user_detail", "list_group_members"},
    "leader": {"user_detail", "search_contact", "list_group_members"},
    "self_attribute": {"user_detail", "search_contact"},
    "relationship": {"user_detail", "search_contact", "list_group_members"},
    "document_qa": {"search_drive", "read_doc", "read_sheet", "search_web", "memory_search",
                    "agent_reach", "mcp"},
    "code_qa": {"gitlab_search_code", "gitlab_tree", "gitlab_read_file"},
    "knowledge": {"memory_search", "search_drive", "read_doc", "search_web",
                  "search_chat", "read_message_thread", "search_minutes",
                  "gitlab_search_code", "gitlab_tree", "gitlab_read_file",
                  "agent_reach", "mcp"},
    "minutes": {"search_minutes", "read_minutes"},
    "web_search": {"search_web", "agent_reach", "mcp"},
    "chitchat": {"memory_search"},
    "leave_query": {"list_approvals", "approval_detail"},
    "leave_create": {"submit_leave", "list_approvals"},
    "document_send": {"search_drive", "read_doc", "send_group_message"},
    "general": {"memory_search", "search_web", "search_chat", "read_message_thread",
                "search_drive", "agent_reach"},
}.items()}

# 兼容旧测试/调用方的内部名字；新代码只读 INTENT_TOOLS
_INTENT_TOOLS = INTENT_TOOLS

# unspoken 不在此列：它需要对真实消息解读（谁没发言/总结某人发言），
# 用固定模板承接会掩盖 LLM 的意图误判；统一走 planner + 工具，由证据决定回答形态。
_FAST_PATH_INTENTS = {
    "group_members", "whole_org", "dept_members",
    "redpacket", "group_owner", "top_leader", "self_attribute",
}


@dataclass(frozen=True)
class IntentDecision:
    """意图裁决结果：后续所有快路径/工具链统一消费这个对象。"""
    intent: str
    raw_intent: str
    scope: str
    target: str
    answer_shape: str
    preferred_tools: tuple[str, ...]
    required_evidence: tuple[str, ...]
    route: str
    confidence: float
    conflicts: tuple[str, ...]
    rationale: str
    need_clarify: bool
    clarify_question: str
    repaired_slots: dict = field(default_factory=dict)
    sub_intents: tuple[dict, ...] = ()

    def apply_to(self, intent: dict) -> dict:
        """把裁决结果写回旧 intent dict（唯一的回写点）。"""
        updated = dict(intent or {})
        updated["intent"] = self.intent
        updated["scope"] = self.scope
        if self.answer_shape:
            updated["answer_shape"] = self.answer_shape
        if self.conflicts:
            updated["intent_layer_conflicts"] = list(self.conflicts)
        if self.repaired_slots:
            slots = dict(updated.get("slots") or {})
            for key, value in self.repaired_slots.items():
                slots.setdefault(key, value)
            updated["slots"] = slots
        if self.sub_intents:
            updated["sub_intents"] = [dict(s) for s in self.sub_intents]
        return updated

    def as_log_dict(self) -> dict:
        return {
            "raw_intent": self.raw_intent,
            "intent": self.intent,
            "scope": self.scope,
            "route": self.route,
            "tools": list(self.preferred_tools),
            "conflicts": list(self.conflicts),
            "confidence": round(self.confidence, 2),
            "rationale": self.rationale,
        }


def intent_layer_enabled() -> bool:
    return os.getenv("INTENT_LAYER_ENABLED", "1") != "0"


def _self_cue_hit(text: str) -> bool:
    """是否明确指向提问者本人（排除「我们/帮我」这类群体或动作主语）。"""
    q = text or ""
    if not _SELF_CUES.search(q):
        return False
    # 去掉群体/动作主语后再判断，避免「我们公司」「帮我查」被当成 self
    return bool(_SELF_CUES.search(_SELF_NEGATIVE.sub("", q)))


def _goal_scope(goal: str) -> str:
    if _GROUP_CUES.search(goal):
        return "group"
    if _ORG_CUES.search(goal):
        return "org"
    if _NAMED_DEPT_RE.search(goal):
        return "dept"
    if _SELF_CUES.search(goal):
        return "self"
    return ""


def _question_explicit_scope(question: str) -> str:
    """问题原文里明确写出的范围；没有就返回空串。

    所有范围词只在这一处判定，语义路由/意图层/向量门禁不再各维护一份。
    """
    q = question or ""
    if _GROUP_CUES.search(q):
        return "group"
    if _ORG_CUES.search(q) or _BARE_ORG_RE.search(q):
        return "org"
    # 「我的部门 / 我们团队 / 我所在中心」：宾语是部门，不能因为「我的」判 self
    if self_dept_span(q):
        return "dept"
    # 外部话题优先于 self：「我的股价」问的是公开行情，不是本人档案。
    if has_external_scope(q):
        return "external"
    if _self_cue_hit(q):
        return "self"
    if _NAMED_DEPT_RE.search(q):
        return "dept"
    return ""


def question_explicit_scope(question: str) -> str:
    """公开的唯一范围判定入口：语义路由/准入层/决策层都读这里。"""
    return _question_explicit_scope(question)


def has_named_dept_scope(question: str) -> bool:
    """问题里是否点名了具体部门（结构后缀识别，不维护部门词表）。"""
    return bool(_NAMED_DEPT_RE.search(str(question or "")))


def _infer_scope(question: str, raw_intent: str, model_scope: str, goal: str) -> str:
    """问题原文范围词优先；无范围词时用模型 scope，最后按意图常量兜底。"""
    explicit = _question_explicit_scope(question)
    if explicit:
        return explicit
    if model_scope in SCOPES and model_scope != "unknown":
        return model_scope
    return _INTENT_SCOPE.get(raw_intent, "unknown")


def role_count_repair(question: str, intent: dict | None) -> dict | None:
    """「数量 + [性别] + 岗位」的唯一修复点，返回 {intent, slots} 或 None。

    规则抽取器仍只有 agent_intent._extract_role_count_query 一份；这里只负责
    把它变成裁决结果，不再由归一化层和 reply_bot 各自再判一次。
    """
    label = str((intent or {}).get("intent") or "")
    if label not in {"whole_org", "general", "dept_members", "group_members"}:
        return None
    try:
        from app.intent.agent_intent import _extract_role_count_query
        role, gender = _extract_role_count_query(question or "")
    except Exception:
        return None
    if not role:
        return None
    slots = {"role": role}
    if gender:
        slots["gender"] = gender
    return {"intent": "role_members", "slots": slots}


def self_role_handoff(question: str, intent: str, slots: dict) -> tuple[str, dict, tuple[dict, ...]]:
    """「我们部门 + 明确岗位」的窄口径 handoff：控制流由代码决定。

    只有 role_members handler 会把自指部门解析成本人真实部门并沿组织层级上溯，
    通用 search_contact 会停在叶子部门，所以这类问题必须强制交给确定性路由。
    """
    role = str((slots or {}).get("role") or "").strip()
    if not role:
        return intent, {}, ()
    try:
        from app.agent_core.planning.plan import mentions_self_dept
        from app.intent.agent_intent import _fallback_multi_tasks
    except Exception:
        return intent, {}, ()
    if (not mentions_self_dept(question)
            or re.search(r"(性格|画像|风格|评价|人设|脾气)", question)):
        return intent, {}, ()
    tasks = _fallback_multi_tasks(question)
    original = intent
    if len(tasks) >= 2:
        sub_intents = (
            {"intent": "role_members", "order": 1, "depends_on": None},
            {"intent": original if original not in ("multi_task", "dept_members")
             else "general", "order": 2, "depends_on": 1},
        )
        print(f"[HANDOFF] {original} -> multi_task: role={role}")
        return "multi_task", {"subtasks": tasks[:2]}, sub_intents
    print(f"[HANDOFF] {original} -> role_members: role={role}")
    return "role_members", {}, ()


def resolve_intent_decision(
    question: str,
    intent_decision: dict | None,
    context: dict | None = None,
) -> IntentDecision:
    """把原始意图 JSON 裁决为可执行的 IntentDecision。"""
    raw = dict(intent_decision or {})
    raw_intent = str(raw.get("intent") or "general").strip() or "general"
    goal = str(raw.get("goal") or "").strip()
    model_scope = str(raw.get("scope") or "").strip().lower()
    # 自由文本 scope 只要不在受控枚举里就当没有，不再维护同义词别名表。
    if model_scope not in SCOPES:
        model_scope = ""  # 未知 scope 不当成范围冲突，交回问题原文裁决
    slots = raw.get("slots") if isinstance(raw.get("slots"), dict) else {}
    answer_shape = str(raw.get("answer_shape") or "text").strip() or "text"
    try:
        confidence = float(raw.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))
    need_clarify = bool(raw.get("need_clarify"))
    clarify_question = str(raw.get("clarify_question") or "").strip()
    if need_clarify and not clarify_question:
        # 要澄清却没问题：主链只能继续往下走，于是被别的快路径抢答
        # （2026-12-15 私聊「确认」被构建日志快路径答成 Jenkins 控制台日志）。
        clarify_question = "能补充一下你想让我做什么吗？"

    explicit_scope = _question_explicit_scope(question)
    scope = explicit_scope or _infer_scope(question, raw_intent, model_scope, goal)
    conflicts: list[str] = []

    # 原文已明确写出范围时，模型自由文本 scope 只是噪声，不能再据此挂澄清卡。
    if (not explicit_scope and model_scope and model_scope != "unknown"
            and model_scope != scope):
        conflicts.append(f"模型 scope={model_scope} 与问题范围 {scope} 冲突")
    goal_scope = _goal_scope(goal)
    if goal_scope and goal_scope != scope:
        conflicts.append(f"goal 范围={goal_scope} 与问题范围 {scope} 冲突")

    final_intent = raw_intent
    if raw_intent == "whole_org":
        if scope == "group":
            conflicts.append("goal/问题指向本群，但 intent=whole_org")
            final_intent = "group_members"
        elif scope == "dept":
            conflicts.append("问题指向具体部门，但 intent=whole_org")
            final_intent = "dept_members"
    elif raw_intent == "group_members" and scope not in ("group", "unknown"):
        conflicts.append(f"intent=group_members 但范围={scope}")
        # 明确的人数/名单诉求不能因为范围不符就被抹成 general。
        final_intent = ("whole_org" if scope == "org"
                        else "dept_members" if scope == "dept"
                        else "web_search" if scope == "external" else "general")
    elif raw_intent == "dept_members" and scope == "group":
        conflicts.append("问题指向本群，但 intent=dept_members")
        final_intent = "group_members"

    # 应用层 handoff：自指岗位查询不能让模型在两条能力不同的路径间随机选
    handoff_slots: dict = {}
    handoff_subs: tuple[dict, ...] = ()
    if not need_clarify:
        final_intent, handoff_slots, handoff_subs = self_role_handoff(
            question, final_intent, slots)

    repair = role_count_repair(question, {"intent": final_intent})
    repaired_slots: dict = dict(handoff_slots)
    if repair:
        repaired_slots.update(repair["slots"])
        conflicts.append(f"数量+岗位诉求覆盖 {final_intent}")
        final_intent = repair["intent"]

    # 外部话题是开放问题：内部统计/查人意图不能拿它去查群聊或通讯录，
    # 统一落到 web_search，交规划器调用 search_web。
    # 复合意图例外：它的范围由子问题各自裁决，不能被整句 scope 压扁。
    # 只有真的带了 ≥2 个子任务才算复合；退化成一个子任务时仍按原子问题改写。
    composite_tasks = [
        str(t).strip() for t in (slots.get("subtasks") or [])
        if isinstance(t, str) and str(t).strip()
    ] if final_intent in _COMPOSITE_INTENTS else []
    if (scope == "external"
            and final_intent not in _EXTERNAL_CAPABLE_INTENTS
            and not (final_intent in _COMPOSITE_INTENTS and len(composite_tasks) >= 2)):
        conflicts.append(f"问题指向外部信息，但 intent={final_intent}")
        final_intent = "web_search"

    if final_intent == "group_members" and answer_shape not in ("count", "list"):
        answer_shape = "count" if re.search(r"(几人|几个人|多少人|人数)", question or "") else "list"

    # 子问题是「模型已经完成的理解」才允许改写意图：模型拆出 ≥2 条独立诉求时
    # 升级 multi_task，让每个子问题走一次完整路由，不靠问法关键词补拆
    # （2026-12-16「群里有几个机器人？根据名字猜性别和用途」只回了群成员列表）。
    # 兜底正则（_fallback_sub_questions）切出的子问题不是模型的理解——它会把
    # 「画一张X，并且要求真实、4K高清」这类单请求的质量约束在「并且」处拆成两条
    # （2026-12-17 image_gen 被硬拆 multi_task，同一条消息发出两段重复拒绝），
    # 因此只能用于覆盖校验，不得据此改写模型意图；
    # 来源由 agent_intent._normalize_intent_result 落 sub_questions_source。
    subs_from_model = [
        str(sq.get("text") or "").strip()
        for sq in (raw.get("sub_questions") or [])
        if isinstance(sq, dict) and str(sq.get("text") or "").strip()
    ]
    if (not need_clarify and final_intent != "multi_task"
            and raw.get("sub_questions_source") == "model"
            and len(subs_from_model) >= 2):
        conflicts.append(
            f"多条诉求({len(subs_from_model)})升级 multi_task: {final_intent}")
        final_intent = "multi_task"
        tasks = subs_from_model[:6]
        repaired_slots["subtasks"] = tasks
        handoff_subs = tuple(
            {"intent": "general", "order": i, "depends_on": None}
            for i in range(1, len(tasks) + 1))
        answer_shape = "text"

    tools = INTENT_TOOLS.get(final_intent, ())

    unresolved = bool(conflicts) and final_intent == raw_intent
    if need_clarify and confidence < 0.85:
        route = "clarify"
    elif unresolved and confidence < 0.9:
        route = "clarify"
        need_clarify = True
        clarify_question = clarify_question or (
            "你是想查本群人数，还是全集团/某个部门人数？"
            if final_intent in _HEADCOUNT_INTENTS else "能补充一下你想查的具体范围吗？")
    elif final_intent in _FAST_PATH_INTENTS:
        route = "fast_path"
    else:
        route = "planner"

    if not intent_layer_enabled():
        return IntentDecision(
            intent=raw_intent,
            raw_intent=raw_intent,
            scope=model_scope or "unknown",
            target=str(slots.get("target") or ""),
            answer_shape=answer_shape,
            preferred_tools=(),
            required_evidence=(),
            route="legacy",
            confidence=confidence,
            conflicts=(),
            rationale="INTENT_LAYER_ENABLED=0，回退旧链路",
            need_clarify=need_clarify,
            clarify_question=clarify_question,
            repaired_slots=repaired_slots,
            sub_intents=handoff_subs,
        )

    rationale = (
        f"问题范围={scope}"
        + (f"；改写 {raw_intent}->{final_intent}" if final_intent != raw_intent else "")
        + ("；存在范围冲突" if conflicts else "")
    )
    return IntentDecision(
        intent=final_intent,
        raw_intent=raw_intent,
        scope=scope,
        target=str(slots.get("target") or slots.get("dept") or ""),
        answer_shape=answer_shape,
        preferred_tools=tools,
        required_evidence=tools,
        route=route,
        confidence=confidence,
        conflicts=tuple(conflicts),
        rationale=rationale,
        need_clarify=need_clarify,
        clarify_question=clarify_question,
        repaired_slots=repaired_slots,
        sub_intents=handoff_subs,
    )
