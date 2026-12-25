# -*- coding: utf-8 -*-
"""群成员子集槽位（slots.member_kind）的唯一受控枚举。

语义由模型判断（问的是机器人/真人/全部），工程只做枚举归一；
群成员工具与意图归一都读这一份，不再各自维护别名表。
"""
from __future__ import annotations

MEMBER_KINDS = frozenset({"all", "human", "bot"})

_ALIASES = {
    "all": "all", "both": "all", "全部": "all", "所有": "all", "所有人": "all",
    "全员": "all", "群成员": "all",
    "human": "human", "humans": "human", "user": "human", "users": "human",
    "person": "human", "people": "human", "真人": "human", "人类": "human",
    "成员": "human", "人": "human",
    "bot": "bot", "bots": "bot", "robot": "bot", "robots": "bot",
    "机器人": "bot", "机器人成员": "bot",
}


def normalize_member_kind(raw: object) -> str:
    """归一模型/参数给出的成员子集；无法识别时返回空串（调用方按默认 all 处理）。"""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if text in MEMBER_KINDS:
        return text
    return _ALIASES.get(text, "")


__all__ = ["MEMBER_KINDS", "normalize_member_kind"]
