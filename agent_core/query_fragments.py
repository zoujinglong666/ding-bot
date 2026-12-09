# -*- coding: utf-8 -*-
"""自然语言查询的关键词片段抽取（规则层）。

设计目标（2026-12-08）：
规则层不再试图用一条正则直接拍板 intent，而是先把用户原句切成
「部门 / 岗位 / 性别 / 询问形态」等可映射片段，再把片段交给意图模型做语义映射。

为什么需要：
「我们部门的女运维有那几个」这种复合查询，整句正则要么全不命中，要么把
「女运维」当成岗位名去通讯录搜（搜不到）。切成片段后：
    dept=我们部门(self) / gender=女 / role=运维 / ask=both
每个片段都能独立映射到查询条件，组合场景的召回与完整性都可测。

约束：
- 纯函数、不依赖 network / LLM，可在规则层同步调用；
- 只抽片段，不判断 intent（intent 由 classify_intent 与模型决定）；
- 片段必须能在原文中按序回溯，便于模型核对，也便于测试定位。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 岗位词表：先复合词（长），再单词（短）。顺序很重要——「产品经理」必须先于
# 「产品」「经理」被尝试，否则会被切成半个词，映射到错误的查询条件。
ROLE_COMPOUND = (
    "部门经理", "部门主管", "区域经理", "产品经理", "项目经理",
    "技术经理", "人事经理", "财务经理", "销售经理",
    "前端工程师", "后端工程师", "全栈工程师", "测试工程师", "运维工程师",
    "算法工程师", "数据分析师", "数据工程师", "UI设计师", "视觉设计师",
    "运营专员", "客服专员", "行政专员", "人事专员", "招聘专员", "产品设计师",
)
ROLE_WORDS = (
    "HRBP", "HR", "CEO", "CTO", "CFO", "COO", "CPO",
    "董事长", "副董事长", "总裁", "副总裁", "总经理", "副总经理",
    "总监", "经理", "主管", "负责人", "组长", "队长",
    "工程师", "专员", "助理", "顾问", "设计师", "会计", "出纳",
    "法务", "运维", "分析师", "研究员", "架构师",
    "前端", "后端", "全栈", "开发", "测试", "运营", "产品", "设计",
    "销售", "市场", "人事", "财务", "客服", "行政", "采购", "商务",
)
_ROLE_ALT = "|".join(sorted(set(ROLE_COMPOUND) | set(ROLE_WORDS), key=len, reverse=True))
# 岗位片段：允许「高级/资深/初级/首席/实习/副」等修饰，但取词时保留核心词
_ROLE_RE = re.compile(r"((?:高级|资深|初级|中级|首席|执行|实习|副)?\s*(?:" + _ROLE_ALT + r"))")

_SELF_DEPT_RE = re.compile(r"(?:我们|咱们|本|我所在|我所在的|本人)\s*的?\s*(?:部门|组)")
# 具名部门：以 部/部门/中心/组/科/室 结尾，长度 2-40，不吞前面的动词
_NAMED_DEPT_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9·（）()\-_/]{2,40}?(?:部|部门|中心|组|科|室))")
_DEPT_BARE = {"部", "部门", "中心", "组", "科", "室", "部门组"}

_GENDER_RE = re.compile(r"(?<!子)(女|男)(?!装|孩|朋友)")
_ASK_LIST_RE = re.compile(
    r"(都有谁|分别是谁|分别有谁|有谁|有哪些人|哪些人|(?:哪|那)几个|(?:哪|那)几位|"
    r"名单|人员列表|都有哪些人)")
_ASK_COUNT_RE = re.compile(
    r"(几个|几位|几名|多少位|多少名|多少人|多少个|人数|多少)")
_TIME_RE = re.compile(r"(今天|昨天|前天|本周|这周|上周|本月|这个月|上个月|今年|去年|最近)")

_ASK_BOTH, _ASK_COUNT, _ASK_LIST = "both", "count", "list"


@dataclass(frozen=True)
class QueryFragments:
    """一条查询被切出的关键词片段（全部可回溯到原文）。"""

    raw: str
    fragments: tuple[str, ...] = ()
    dept: str = ""
    dept_is_self: bool = False
    role: str = ""
    gender: str = ""
    ask_shape: str = ""
    ask_text: str = ""
    time: str = ""
    _spans: tuple[tuple[int, int], ...] = field(default=(), repr=False)

    @property
    def has_query_condition(self) -> bool:
        """是否有可用于数据库/通讯录筛选的条件。"""
        return bool(self.dept or self.role or self.gender)

    def as_dict(self) -> dict:
        return {
            "raw": self.raw,
            "fragments": list(self.fragments),
            "dept": {"text": self.dept, "self": self.dept_is_self} if self.dept else {},
            "role": self.role,
            "gender": self.gender,
            "ask_shape": self.ask_shape,
            "ask_text": self.ask_text,
            "time": self.time,
        }

    def to_slots(self) -> dict:
        """映射成规则层 slots；只放非空项，避免给下游制造空槽位。"""
        slots: dict = {}
        if self.dept:
            slots["dept"] = self.dept
        if self.role:
            slots["role"] = self.role
        if self.gender:
            slots["gender"] = self.gender
        if self.ask_shape == _ASK_COUNT:
            slots["answer_shape"] = "count"
        elif self.ask_shape in (_ASK_LIST, _ASK_BOTH):
            slots["answer_shape"] = "list"
        return slots


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    """把已消费的片段替换成空格，保证后续片段不会重复吃掉。"""
    chars = list(text)
    for start, end in spans:
        for i in range(max(0, start), min(len(chars), end)):
            chars[i] = " "
    return "".join(chars)


def extract_fragments(question: str) -> QueryFragments:
    """把原句切成 部门 / 性别 / 岗位 / 询问形态 / 时间 片段。"""
    raw = str(question or "").strip()
    if not raw:
        return QueryFragments(raw="")
    spans: list[tuple[int, int]] = []
    got: list[tuple[int, str]] = []

    def push(start: int, end: int, text: str) -> None:
        """记录片段；与已有片段重叠时丢弃，避免「有那几个」被拆成两条。"""
        for s, e in spans:
            if start < e and s < end:
                return
        spans.append((start, end))
        got.append((start, text))

    # 1) 部门：先认代词（我们部门/本组），再认具名（运维组/数据信息中心）
    dept = ""
    dept_is_self = False
    m = _SELF_DEPT_RE.search(raw)
    if m:
        dept, dept_is_self = m.group(0).strip(), True
        push(m.start(), m.end(), dept)
    if not dept:
        for m in _NAMED_DEPT_RE.finditer(raw):
            name = m.group(1).strip()
            if name in _DEPT_BARE:
                continue
            dept = name
            push(m.start(), m.end(), name)
            break

    # 2) 性别：子女/男装等不算
    gender = ""
    m = _GENDER_RE.search(_blank(raw, spans))
    if not m:
        m = _GENDER_RE.search(raw)
    if m:
        gender = m.group(1)
        push(m.start(), m.end(), gender)

    # 3) 询问形态：先认「名单」词，再认「数量」词；两者都有 = both
    ask_text = ""
    ask_shape = ""
    masked = _blank(raw, spans)
    m_list = _ASK_LIST_RE.search(masked)
    m_count = _ASK_COUNT_RE.search(masked)
    if m_list:
        ask_text = m_list.group(0)
        push(m_list.start(), m_list.end(), ask_text)
    if m_count:
        # 「有那几个」同时命中名单词与数量词：片段只保留最长的一条，
        # 但询问形态仍是 both（既要数量也要名单）。
        if not ask_text:
            ask_text = m_count.group(0)
        push(m_count.start(), m_count.end(), m_count.group(0))
        ask_shape = _ASK_BOTH if m_list else _ASK_COUNT
    elif m_list:
        ask_shape = _ASK_LIST

    # 4) 时间
    time_text = ""
    m = _TIME_RE.search(raw)
    if m:
        time_text = m.group(1)
        push(m.start(), m.end(), time_text)

    # 5) 岗位：在剩余文本里找职词（性别/部门/询问已挖掉，避免「女运维」整体当岗位）
    role = ""
    m = _ROLE_RE.search(_blank(raw, spans))
    if m:
        role = m.group(1).strip()
        # 修饰词与职词之间可能隔着已被挖空的位置，真实起点要跳过前导空白，
        # 否则会与相邻的性别片段重叠而被丢弃。
        lead = len(m.group(1)) - len(m.group(1).lstrip())
        push(m.start() + lead, m.end(), role)

    ordered = tuple(text for _, text in sorted(got))
    return QueryFragments(
        raw=raw,
        fragments=ordered,
        dept=dept,
        dept_is_self=dept_is_self,
        role=role,
        gender=gender,
        ask_shape=ask_shape,
        ask_text=ask_text,
        time=time_text,
        _spans=tuple(sorted(spans)),
    )


# 只有「查人/查组织」类意图才接受部门/岗位/性别片段。
# 文档、知识、闲聊里的「运维组」只是内容的一部分，不能写进 dept 槽位去查通讯录。
_PEOPLE_INTENTS = frozenset({
    "role_members", "dept_members", "person_profile", "contact_info",
    "executives", "whole_org", "multi_task",
})


def merge_into_slots(slots: dict, frags: QueryFragments, intent: str = "") -> dict:
    """把片段补进已有 slots：只补空、只纠正被性别污染的岗位名。"""
    if not isinstance(slots, dict):
        return slots
    if intent and intent not in _PEOPLE_INTENTS:
        return slots
    current_role = str(slots.get("role") or "").strip()
    if frags.role and (
            not current_role
            # 「女运维」这种把性别当岗位前缀的脏值，用片段里的干净岗位覆盖
            or (frags.gender and current_role.startswith(frags.gender))
            or (current_role not in frags.role and frags.role in current_role)):
        slots["role"] = frags.role
    if frags.gender:
        slots.setdefault("gender", frags.gender)
    if frags.dept:
        slots.setdefault("dept", frags.dept)
    if frags.ask_shape and not slots.get("answer_shape"):
        mapped = frags.to_slots().get("answer_shape")
        if mapped:
            slots["answer_shape"] = mapped
    return slots


def format_for_llm(frag: dict | QueryFragments) -> str:
    """渲染成给模型的片段清单（含每个片段对应的槽位，便于逐条映射）。"""
    data = frag.as_dict() if isinstance(frag, QueryFragments) else (frag or {})
    lines: list[str] = []
    dept = data.get("dept") or {}
    if dept.get("text"):
        mark = "（代词，需解析成提问者真实部门）" if dept.get("self") else ""
        lines.append(f"- 部门：{dept['text']}{mark} → slots.dept")
    if data.get("role"):
        lines.append(f"- 岗位：{data['role']} → slots.role")
    if data.get("gender"):
        lines.append(f"- 性别：{data['gender']} → slots.gender")
    if data.get("ask_shape"):
        shape = {"count": "只要数量", "list": "要名单", "both": "数量+名单"}[data["ask_shape"]]
        lines.append(f"- 询问：{data.get('ask_text') or ''}（{shape}）→ slots.answer_shape")
    if data.get("time"):
        lines.append(f"- 时间：{data['time']} → slots.time")
    if not lines:
        return ""
    lines.append("映射规则：片段里有的条件必须保留，片段里没有的条件一律不得添加；")
    lines.append("      例如原文没写「女」，就不得给 gender 填「女」。")
    return "\n".join(lines)
