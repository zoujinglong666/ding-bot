# -*- coding: utf-8 -*-
"""机器人身份自动识别：名字只从运行时数据取，代码里不维护名单。

来源优先级：
1. DWS 群成员接口的 `bots` 分桶（权威，群成员接口自己区分人/机器人）
2. 消息元数据里的 bot 标识字段（senderType / isBot / ...），逐条判定
3. `group_config.ROBOT_NAMES`（来自用户配置或环境变量，不是代码硬编码）

机器人改名、加后缀或昵称简写时，用名字归一化匹配别名，而不是枚举别名。
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Iterable

# 消息里可能出现的 bot 类型字段与取值
_BOT_TYPE_KEYS = ("senderType", "sender_type", "userType", "user_type", "memberType")
_BOT_TYPE_VALUES = frozenset({"bot", "robot", "app", "application", "2", "1"})
_BOT_FLAG_KEYS = ("isBot", "is_bot", "bot", "isRobot", "is_robot")
_BOT_FLAG_VALUES = frozenset({"true", "1", "yes", "y"})


_DECORATION_RE = re.compile(r"^[\W_]+|[\W_]+$")
_ROLE_SUFFIX_RE = re.compile(r"(机器人|robot|bot|小助手)$", re.IGNORECASE)


def _pick(obj: Any, *keys: str) -> Any:
    if not isinstance(obj, dict):
        return None
    for key in keys:
        value = obj.get(key)
        if value not in (None, ""):
            return value
    return None


def normalize_bot_name(name: Any) -> str:
    """把机器人名字归一化为可比较的键：去装饰/角色后缀 + 折叠 ASCII 重复段。

    例如同一个机器人的全称、简写和带 `++` 的昵称会得到相同的键；
    该规则从名字本身推导，不依赖任何预先写死的别名表。
    """
    text = str(name or "").strip().lower()
    for _ in range(2):
        text = _DECORATION_RE.sub("", text)
        text = _ROLE_SUFFIX_RE.sub("", text)
    if len(text) >= 6 and re.fullmatch(r"[a-z0-9]+", text):
        for size in range(3, len(text) // 2 + 1):
            if len(text) % size:
                continue
            unit = text[:size]
            if text == unit * (len(text) // size):
                return unit
    return text


def is_bot_sender(sender: Any, bot_names: Iterable[Any]) -> bool:
    """判断发送者是否机器人（全名/别名/昵称变体统一匹配）。"""
    key = normalize_bot_name(sender)
    if not key:
        return False
    return any(key == normalize_bot_name(name) for name in (bot_names or ()))


def is_bot_message(msg: Any) -> bool:
    """从消息元数据判断是否机器人消息（逐条判定，不依赖名字表）。"""
    if not isinstance(msg, dict):
        return False
    for key in _BOT_TYPE_KEYS:
        value = str(msg.get(key) or "").strip().lower()
        if value in _BOT_TYPE_VALUES:
            return True
    for key in _BOT_FLAG_KEYS:
        value = msg.get(key)
        if value is True or str(value or "").strip().lower() in _BOT_FLAG_VALUES:
            return True
    return False


def bot_names_from_roster(bots: Any, users: Any = None) -> set[str]:
    """从群成员接口的机器分桶 + 用户配置生成机器人名字集合。

    `bots` 是 DWS `chat +chat-members-list` 返回的机器人列表，权威来源；
    `users` 里若带 bot 标识也一并收集，兼容接口分桶不完整的情况；
    用户配置的 ROBOT_NAMES 只做兜底，代码里不再维护硬编码名单。
    """
    names: set[str] = set()
    for row in (bots or []):
        if not isinstance(row, dict):
            continue
        value = _pick(row, "name", "botName", "nick", "userName", "senderName")
        if value:
            names.add(str(value).strip())
    for row in (users or []):
        if isinstance(row, dict) and _bot_flag_set(row):
            value = _pick(row, "name", "botName", "nick", "userName")
            if value:
                names.add(str(value).strip())
    try:
        from group_config import ROBOT_NAMES
        for value in (ROBOT_NAMES or []):
            if value:
                names.add(str(value).strip())
    except (ImportError, TypeError):
        pass
    names.discard("")
    return names


def _bot_flag_set(obj: dict) -> bool:
    for key in _BOT_TYPE_KEYS:
        if str(obj.get(key) or "").strip().lower() in _BOT_TYPE_VALUES:
            return True
    for key in _BOT_FLAG_KEYS:
        value = obj.get(key)
        if value is True or str(value or "").strip().lower() in _BOT_FLAG_VALUES:
            return True
    return False
