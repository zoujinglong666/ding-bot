# -*- coding: utf-8 -*-
"""管理员私聊入口：把「给自己发消息」的自聊会话当成管理员控制台。

为什么需要它
------------
请假（尤其是病假）会带出假期类型、起止时间、事由、职务代理人、审批路径，
这些信息在群里展示等于全公司可见。群里只适合做公开问答，隐私的写操作应该
有一条只属于管理员的通道。

钉钉的「自聊会话」（和自己的聊天窗口）不需要额外创建应用机器人：
- 事件流 `user_im_message_receive_o2o_all` 能收到自己发给自己的消息；
- `dws chat +messages-send --as user --open-dingtalk-id <自己>` 能回到这个会话。

因此本模块只做三件事，且全部是纯逻辑，方便单测：
1. 识别命令前缀（默认 `/`，兼容全角 `／`）；
2. 记住哪些 conversation_id 是自聊入口（只有这些会话会被当成控制台）；
3. 校验发送人必须是配置的管理员/所有者本人。

安全边界（刻意写窄，宁可漏触发也不要误触发）：
- 只有「自己发给自己的会话」+「管理员本人」+「/ 开头」三条同时成立才执行；
- 管理员给同事发的普通私聊即使以 `/` 开头也不会被当命令（会话 ID 不匹配）；
- 机器人回复本身不以 `/` 开头，因此不会形成自触发循环。
"""
from __future__ import annotations

import os
import re

# conversation_id -> 该会话主人的 openDingTalkId（也就是当前的登录身份）
# 2026-12-08 修复：新增 open_id -> conversation_id 反向表。
# 原因：原实现只保存一个全局自聊会话，配置多个管理员时，管理员 B 的群内请假
# 会被转到所有者 A 的会话，且回复也会发给 A，造成跨管理员隐私串扰。
_DIRECT_CHATS: dict[str, str] = {}
_OWNER_CHATS: dict[str, str] = {}

_FULLWIDTH_PREFIX = "／"
_DEFAULT_PREFIXES = ("/", _FULLWIDTH_PREFIX)


def command_prefixes() -> tuple[str, ...]:
    """读取命令前缀；支持环境变量覆盖成 `/,ai` 这种形式。"""
    raw = os.getenv("DM_COMMAND_PREFIX", "").strip()
    if not raw:
        return _DEFAULT_PREFIXES
    items = tuple(x.strip() for x in re.split(r"[,;，；\s]+", raw) if x.strip())
    return items or _DEFAULT_PREFIXES


def strip_command(text: str) -> str | None:
    """命中命令前缀时返回去掉前缀后的内容（可能为空串），否则 None。

    前缀后允许紧跟一个空格，也允许直接接中文（`/请假`）。
    """
    raw = str(text or "").lstrip()
    for prefix in command_prefixes():
        if prefix and raw.startswith(prefix):
            return raw[len(prefix):].strip()
    return None


def is_command(text: str) -> bool:
    return strip_command(text) is not None


def register(chat_id: str, open_id: str) -> None:
    """登记一个可执行命令的私聊会话（自聊会话由启动时解析得到）。"""
    cid = str(chat_id or "").strip()
    oid = str(open_id or "").strip()
    if cid and oid:
        _DIRECT_CHATS[cid] = oid
        _OWNER_CHATS[oid] = cid


def forget(chat_id: str) -> None:
    cid = str(chat_id or "").strip()
    oid = _DIRECT_CHATS.pop(cid, None)
    if oid:
        _OWNER_CHATS.pop(oid, None)


def is_direct(chat_id: str) -> bool:
    """是否是已登记的私聊控制台会话。"""
    return str(chat_id or "").strip() in _DIRECT_CHATS


def open_id_for(chat_id: str) -> str:
    """私聊会话对应的接收人 openDingTalkId；用于回消息。"""
    return _DIRECT_CHATS.get(str(chat_id or "").strip(), "")


def chat_id_for(open_id: str) -> str:
    """2026-12-08 新增：按管理员查其自己的自聊会话。"""
    return _OWNER_CHATS.get(str(open_id or "").strip(), "")


def is_owner_of(chat_id: str, open_id: str) -> bool:
    """2026-12-08 新增：会话和发送人是否属于同一个管理员。"""
    expected = open_id_for(chat_id)
    return bool(expected and expected == str(open_id or "").strip())


def clear() -> None:
    """测试用：清空登记表。"""
    _DIRECT_CHATS.clear()
    _OWNER_CHATS.clear()


def entry_enabled() -> bool:
    """私聊入口总开关；默认开启，`OWNER_DM_ENTRY=0` 可关闭。"""
    return os.getenv("OWNER_DM_ENTRY", "1").strip() != "0"


def is_admin_sender(open_id: str, admin_ids) -> bool:
    """只认配置里的管理员/所有者 ID，不按昵称判断。"""
    oid = str(open_id or "").strip()
    return bool(oid and oid in {str(x).strip() for x in admin_ids if str(x).strip()})
