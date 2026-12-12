# -*- coding: utf-8 -*-
"""禅道 → CodeBuddy 的人工介入流程（只在管理员私聊入口运行）。

两步：
1) 发 bug 链接 → 抓禅道正文，回摘要并请求「确认 <仓库绝对路径>」；
2) 回复确认 + 路径（可附要求）→ 调 CodeBuddy CLI 生成 diff，只展示不落盘。

状态只存进程内、TTL 15 分钟；取消/完成即清除。
"""
from __future__ import annotations

import os
import re
import time

import zentao_tools
import codebuddy_tools

# 跨轮状态统一到 sqlite，重启不丢、多 worker 共享
from agent_core.turn_state import StateDict

_PENDING = StateDict("zentao")
TTL = 900
_CONFIRM_RE = re.compile(r"^\s*确认\b", re.I)
_CANCEL_RE = re.compile(r"^\s*(取消|算了|不修了)\b")


def _key(chat_id: str, sender_id: str) -> str:
    return f"{chat_id}|{sender_id}"


def _path_from(text: str) -> str:
    t = str(text or "").strip()
    m = re.search(r"([A-Za-z]:\\[^\s,，;；]+|/[^\s,，;；]+)", t)
    if m:
        return m.group(1).strip()
    parts = t.split()
    return parts[-1].strip("，,。") if len(parts) > 1 else ""


async def start(chat_id: str, sender_id: str, url: str) -> str:
    bug = await zentao_tools.fetch_bug(url)
    _PENDING[_key(chat_id, sender_id)] = {
        "url": url, "bug": bug, "expires": time.time() + TTL}
    summary = zentao_tools.summarize(bug)
    return (f"已读取禅道 bug，仅在此私聊窗口展示：\n{summary}\n\n"
            "请人工确认：回复「确认 <仓库绝对路径>」，可附补充要求；"
            "回复「取消」放弃。CodeBuddy 只生成 diff，不改文件、不提交。")


async def continue_flow(chat_id: str, sender_id: str, text: str) -> str | None:
    key = _key(chat_id, sender_id)
    pending = _PENDING.get(key)
    if not pending:
        return None
    if time.time() > float(pending.get("expires") or 0):
        _PENDING.pop(key, None)
        return None
    if _CANCEL_RE.search(text):
        _PENDING.pop(key, None)
        return "已取消这次禅道修复。"
    if not _CONFIRM_RE.search(text):
        return ("待确认：请回复「确认 <仓库绝对路径>」继续，"
                "或「取消」放弃（bug 摘要见上一条）。")
    repo = _path_from(text)
    if not repo:
        return "还缺仓库路径：请回复「确认 D:\\workCode\\...「（可附补充说明）。"
    extra = re.sub(r"^\s*确认\b", "", text, flags=re.I)
    extra = extra.replace(repo, " ").strip(" ，,。:")
    _PENDING.pop(key, None)
    patch = await codebuddy_tools.generate_patch(pending["bug"], repo, extra)
    return f"CodeBuddy 生成的补丁（未落盘）：\n{put_patch_fence(patch)}"


def put_patch_fence(text: str) -> str:
    t = str(text or "").strip()
    return f"```diff\n{t}\n```" if "```" not in t else t


def clear() -> None:
    _PENDING.clear()
