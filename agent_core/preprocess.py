# -*- coding: utf-8 -*-
"""意图执行前的统一规范化：mention 剥离 + 部门代词解析。

所有确定性 handler 入口（群聊 dispatch / 单聊 / 补全 fallback）都应经过这里。
handler 内部原有的解析保留作幂等兜底：前置层已把 slots.dept 换成真名后，
_is_self_dept_hint 返回 False，不会重复解析，直接调用 handler 的老路径也不受影响。
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Awaitable, Callable

_MENTION_RE = re.compile(r"@[^\s@]+")
_SELF_DEPT_RE = re.compile(r"(我们|我的|本|当前|所在|这个|本人)\S{0,4}(部门|组)")
_SELF_DEPT_WORDS = {
    "我们部门", "我的部门", "本部门", "当前部门", "我们组", "我所在部门",
    "本人部门", "这个部门", "我们部门里", "我们组里", "本组", "我的组",
}

# 只有这些意图才需要解析部门代词，避免普通闲聊多做一次通讯录查询
DEPT_RELATED_INTENTS = {"dept_members", "role_members", "contact_info", "leader"}

# 工具层权限网关的拒绝文案（reply_bot._tool_gate 发出）。
# 各 handler 必须识别这些标记，否则会把「无权限」误报成「查不到/字段不完整」。
_PERMISSION_DENIED_MARKERS = (
    "只能查询自己的档案", "仅管理员可用", "没有权限", "不在你的权限范围")
PERMISSION_HINT = "查他人的个人档案需要管理员权限，我无法提供。"


def permission_denied(observation: str) -> bool:
    text = str(observation or "")
    return any(marker in text for marker in _PERMISSION_DENIED_MARKERS)


def strip_mentions(text: str) -> str:
    return _MENTION_RE.sub(" ", str(text or "")).strip()


def is_self_dept_hint(dept: str) -> bool:
    d = str(dept or "").strip()
    return d in _SELF_DEPT_WORDS or bool(_SELF_DEPT_RE.fullmatch(d))


async def normalize_slots(
        question: str,
        slots: dict[str, Any] | None,
        asker_dept: Callable[[], Awaitable[str]],
        intent_label: str = "") -> dict[str, Any]:
    """返回规范化后的 slots（不修改入参）。

    部门槽位是「我们部门 / 我的组」这类代词时，用 asker_dept 取提问者真实部门。
    解析不到则清空 dept：宁可交回主链兜底，也不拿代词编造部门名。
    """
    out = dict(slots or {})
    # 不变量（system prompt 已声明）：不得编造 current_input 中不存在的实体。
    # target_name 按契约只能填原句里明确出现的人名；模型偶尔把第二人称「你」
    # 当成「当前用户」解析，写出原句没有的名字，导致随便一问就弹出提问人卡片。
    # 在唯一规范化点丢弃未落地的名字，不猜语义、不维护词表。
    name = str(out.get("target_name") or "").strip()
    if name and name not in (question or ""):
        out.pop("target_name", None)
    dept = str(out.get("dept") or "").strip()
    hinted = is_self_dept_hint(dept) or bool(_SELF_DEPT_RE.search(question or ""))
    if not hinted or (intent_label and intent_label not in DEPT_RELATED_INTENTS and not dept):
        return out
    real = (await asker_dept()) or ""
    if not real:
        out.pop("dept", None)
        return out
    out["dept"] = real
    return out
