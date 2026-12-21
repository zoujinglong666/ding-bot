# -*- coding: utf-8 -*-
"""禅道 → CodeBuddy 的人工介入流程（只在管理员私聊入口运行）。

绝不主动修复：任何入口（私聊发链接 / 轮询发现新 bug）都只回摘要与通知，
必须用户本人回复「确认修复」后才调 CodeBuddy CLI 生成 diff。轮询路径只发通知、
连确认都不问（用户想修时自己发链接）。

流程：
1) 发 bug 链接 → 抓禅道正文，回摘要并请求「确认修复」；
2) 回复「确认修复」（可附仓库路径与补充要求）→ 生成 diff，只展示不落盘；
3) 若开启落盘，再回复「确认落盘」才 git apply（不提交、不推送）。

状态跨重启保留、TTL 15 分钟；取消/完成即清除。
"""
from __future__ import annotations

import os
import re
import time

from app.tools import zentao_tools
from app.tools import codebuddy_tools

# 跨轮状态统一到 sqlite，重启不丢、多 worker 共享
from app.agent_core.turn_state import StateDict

_PENDING = StateDict("zentao")
TTL = 900
# 「确认修复」：可带仓库路径与补充要求，但整句须以「确认修复」起头，
# 绝不能用宽泛的「确认」——否则「确认落盘」会被误当成修复授权。
_FIX_CONFIRM_RE = re.compile(r"^\s*确认(?:修复|修一下|修一下这个|generate)?\b", re.I)
# 兼容旧两步确认「确认 <路径>」：不带「修复」时仅在确实带路径才认（见 continue_flow）
_CONFIRM_RE = re.compile(r"^\s*确认\b", re.I)
# 落盘确认必须整句匹配，避免把「确认修复 D:\repo」误当成落盘授权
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


async def prepare_bug_notice(url: str) -> str:
    """轮询发现新 bug 时的通知文本：只抓摘要，不建 pending、不生成补丁。

    轮询不把用户拉进修复流程（不主动修复）；想修时用户自己发链接走 start。
    """
    try:
        bug = await zentao_tools.fetch_bug(url)
        summary = zentao_tools.summarize(bug)
    except Exception as e:
        return f"禅道新增 bug 读取失败（{type(e).__name__}）：{url}\n请手动发链接重试。"
    return (f"🆕 禅道新增 bug（未修复）：\n{summary}\n\n"
            f"如需修复，请在私聊发该链接或「修复#{zentao_tools.bug_id_from_url(url)}」。")


async def start(chat_id: str, sender_id: str, url: str) -> str:
    """发链接入口：只抓摘要 + 请求「确认修复」，绝不在此调 CodeBuddy。"""
    bug = await zentao_tools.fetch_bug(url)
    summary = zentao_tools.summarize(bug)
    _PENDING[_key(chat_id, sender_id)] = {
        "kind": "fix", "url": url, "bug": bug, "expires": time.time() + TTL}
    hint = "（默认仓库 " + _default_repo() + "）" if _default_repo() else ""
    return (f"已读取禅道 bug，仅在此私聊窗口展示：\n{summary}\n\n"
            f"如需修复请回复「确认修复」{hint}，可附补充要求；回复「取消」放弃。"
            "确认后才调用 CodeBuddy 生成 diff，只展示不落盘。")


async def continue_flow(chat_id: str, sender_id: str, text: str) -> str | None:
    # 引用块剥离唯一口径（agent_intent.strip_quoted）：私聊入口会把被引用原文
    # 压成问题首行（with_quoted_context），确认/取消/路径必须按本轮真实诉求匹配。
    # 2026-12-21 事故：引用机器人消息后回「确认修复」，行首锚定正则被引用块
    # 挡住，确认永远落不下来，机器人反复重问「待确认」。
    # 注意：剥完为空时不回落原文——机器人自己的消息里就含「确认修复」字样，
    # 回落会把纯引用误当成授权。
    try:
        from app.intent.agent_intent import strip_quoted
        text = strip_quoted(text)
    except Exception:
        text = str(text or "").strip()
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
    kind = pending.get("kind", "fix")
    if kind == "apply_patch":
        if not _APPLY_CONFIRM_RE.search(text):
            return "待确认落盘：请回复「确认落盘」应用补丁，或「取消」放弃。"
        repo = str(pending.get("repo") or "")
        patch = str(pending.get("patch") or "")
        _PENDING.pop(key, None)
        return codebuddy_tools.apply_patch(repo, patch)

    # fix 阶段：必须「确认修复」（或兼容旧「确认 <路径>」）才生成 diff。
    # 「确认落盘」不含路径、也不以「确认修复」起头，绝不会在此被当成修复授权。
    fix_confirmed = bool(_FIX_CONFIRM_RE.search(text))
    path = _path_from(text)
    legacy_confirmed = bool(_CONFIRM_RE.search(text)) and bool(path)
    if not fix_confirmed and not legacy_confirmed:
        return ("待确认：请回复「确认修复」继续（可附仓库路径与补充要求），"
                "或「取消」放弃（bug 摘要见上一条）。")
    repo = path or _default_repo()
    if not repo:
        return "还缺仓库路径：请回复「确认修复 D:\\workCode\\...」（可附补充说明）。"
    extra = re.sub(r"^\s*确认(?:修复)?\b", "", text, flags=re.I)
    extra = extra.replace(repo, " ").strip(" ，,。:")
    _PENDING.pop(key, None)
    patch = await codebuddy_tools.generate_patch(pending["bug"], repo, extra)
    if str(patch).startswith(codebuddy_tools.EXEC_FAILED_PREFIX):
        # I3 故障必告：补丁生成失败如实返回，不包 diff 围栏冒充补丁，
        # 也不挂 apply_patch 待确认（2026-12-21：worktree 创建失败仍问「确认落盘」）。
        return str(patch)
    diff_text = f"CodeBuddy 生成的补丁：\n{put_patch_fence(patch)}"
    if _apply_enabled():
        # I6：写原仓库必须用户本人再确认一次。确认修复只出 diff，落盘另需授权。
        _PENDING[key] = {
            "kind": "apply_patch", "url": pending.get("url", ""), "repo": repo,
            "patch": patch, "expires": time.time() + TTL}
        return (diff_text + f"\n\n（仓库 {repo}，尚未落盘）请确认落盘：回复「确认落盘」"
                "应用到当前工作区；回复「取消」放弃。不提交、不推送。")
    return diff_text + "\n\n（未落盘、未提交、未推送）"


def accepts_bare_reply(chat_id: str, sender_id: str, text: str) -> bool:
    """私聊入口放行规则：这个人有禅道挂起项、且这句话是确认/取消应答 → 允许免 `/`。

    与 pending_action.accepts_bare_reply 同构：入口层只问放行函数，不另判词表；
    确认词表（确认修复/确认落盘/确认 <路径>）仍只在本模块解释。
    """
    key = _key(chat_id, sender_id)
    pending = _PENDING.get(key)
    if not pending:
        return False
    if time.time() > float(pending.get("expires") or 0):
        return False
    try:
        from app.intent.agent_intent import strip_quoted
        ask = strip_quoted(text)
    except Exception:
        ask = str(text or "")
    if not ask:
        return False
    # 应答词与挂起阶段一一对应：fix 阶段不认「确认落盘」，apply 阶段不认「确认修复」，
    # 避免「确认落盘」在 fix 挂起上被放行后又被 continue_flow 拒掉，来回打转。
    if _CANCEL_RE.search(ask):
        return True
    if str(pending.get("kind") or "fix") == "apply_patch":
        return bool(_APPLY_CONFIRM_RE.search(ask))
    return bool(_FIX_CONFIRM_RE.search(ask)
                or (_CONFIRM_RE.search(ask) and _path_from(ask)))


def put_patch_fence(text: str) -> str:
    t = str(text or "").strip()
    return f"```diff\n{t}\n```" if "```" not in t else t


def clear() -> None:
    _PENDING.clear()
