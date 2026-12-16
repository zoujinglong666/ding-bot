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
# 落盘确认必须整句匹配，避免把「确认 D:\repo」误当成落盘授权
_APPLY_CONFIRM_RE = re.compile(r"^\s*确认(?:落盘|应用|写入)?\s*$", re.I)
_CANCEL_RE = re.compile(r"^\s*(取消|算了|不修了)\b")


def _key(chat_id: str, sender_id: str) -> str:
    """确认状态按人归口（sender_id = openDingTalkId）。

    轮询触发时拿不到真实会话 id（chat_id 可能为空），但用户随后从自己的
    私聊回复时 sender_id 仍是同一个 openDingTalkId；用 chat_id 拼 key 会
    让轮询发起的确认无处落地。zentao_flow 只在管理员私聊里跑，一人一会话，
    sender_id 已足够唯一，故 chat_id 不参与 key（保留参数以兼容调用方）。
    """
    return str(sender_id or "")


def _path_from(text: str) -> str:
    t = str(text or "").strip()
    m = re.search(r"([A-Za-z]:\\[^\s,，;；]+|/[^\s,，;；]+)", t)
    if m:
        return m.group(1).strip()
    parts = t.split()
    return parts[-1].strip("，,。") if len(parts) > 1 else ""


def _default_repo() -> str:
    """发链接直修时用的固定仓库；未配置返回空，回落两步确认。"""
    return os.getenv("ZENTAO_FIX_REPO", "").strip()


def _apply_enabled() -> bool:
    """是否启用「生成 diff 后确认落盘」；默认关闭，保持只展示 diff。"""
    return os.getenv("ZENTAO_FIX_APPLY", "").strip().lower() in (
        "1", "true", "yes", "on")


async def start(chat_id: str, sender_id: str, url: str) -> str:
    bug = await zentao_tools.fetch_bug(url)
    summary = zentao_tools.summarize(bug)
    repo = _default_repo()
    if repo:
        # 配置了默认仓库：发链接即直修。是否落盘由 ZENTAO_FIX_APPLY 决定，
        # 裁决只在这一处，reply_bot 入口不另判。
        patch = await codebuddy_tools.generate_patch(bug, repo)
        if _apply_enabled():
            # I6：写原仓库必须用户本人确认。先把 diff 暂存，等「确认落盘」
            # 后才 git apply；确认前不碰原仓库。
            _PENDING[_key(chat_id, sender_id)] = {
                "kind": "apply_patch", "url": url, "repo": repo,
                "patch": patch, "expires": time.time() + TTL}
            return (f"已读取禅道 bug 并生成补丁（仓库 {repo}，尚未落盘）：\n"
                    f"{put_patch_fence(patch)}\n\n"
                    "请确认落盘：回复「确认落盘」应用到原仓库当前工作区；"
                    "回复「取消」放弃。落盘后不提交、不推送。")
        return f"已读取禅道 bug 并生成补丁（仓库 {repo}，未落盘）：\n{put_patch_fence(patch)}"
    _PENDING[_key(chat_id, sender_id)] = {
        "url": url, "bug": bug, "expires": time.time() + TTL}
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
    kind = pending.get("kind", "generate_patch")
    if kind == "apply_patch":
        if not _APPLY_CONFIRM_RE.search(text):
            return "待确认落盘：请回复「确认落盘」应用补丁，或「取消」放弃。"
        repo = str(pending.get("repo") or "")
        patch = str(pending.get("patch") or "")
        _PENDING.pop(key, None)
        return codebuddy_tools.apply_patch(repo, patch)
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
