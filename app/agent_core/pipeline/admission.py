# -*- coding: utf-8 -*-
"""准入裁决：这条消息要不要进入业务管线。

纯函数：只消费入参事实，不调工具、不发消息、不读全局状态。
覆盖三类「确定性准入」：群白名单、私聊固定回复、实现细节安全边界。
其他确定性命令（代理/合并/打卡/禅道/待确认/图片/请假）需要真实 I/O，
由 `reply_bot._stage_admission` 按同一 Decision 契约执行。

对应 AGENTS.md：判断只有一个归属点，入口层不各自造词表。
"""
from __future__ import annotations

from app.agent_core.pipeline.decision import CONTINUE, REPLY, STOP, Decision

# 实现细节属于安全边界：任何人不答，避免泄露模型/架构/提示词/密钥线索。
IMPL_REFUSAL = "这个我不方便透露哈，可以问我能帮你做什么。"
DM_READY_TEXT = ("{name}，在的～私聊控制台已连通。"
                 "直接输入问题就能对话；请假直接说日期和类型即可。")
DM_USAGE_TEXT = "请用 / 开头输入命令；直接输入问题也可以对话。"

GROUP_DENIED = "group_denied"
DM_PING = "dm_ping"
DM_USAGE = "dm_usage"


def decide_inbound(
    *,
    is_dm: bool,
    group_allowed: bool,
    dm_self_check: bool,
    raw_text: str,
    media_only: bool,
    name: str,
) -> Decision:
    """准入的第一步：群白名单 + 私聊自检/空命令。

    返回 `CONTINUE` 表示继续走业务管线；`STOP`/`REPLY` 由编排点直接落地。
    安全边界（`implementation_probe`）在内容语义分析之后判定，
    因为它依赖结构化风险标记，不能在这里猜。
    """
    if not is_dm and not group_allowed:
        return Decision(STOP, reason=GROUP_DENIED)
    if is_dm and dm_self_check:
        return Decision(REPLY, answer=DM_READY_TEXT.format(name=name),
                        tag="DM-PING", reason=DM_PING)
    if is_dm and not str(raw_text or "").strip() and not media_only:
        return Decision(REPLY, answer=DM_USAGE_TEXT,
                        tag="DM-USAGE", reason=DM_USAGE)
    return Decision(CONTINUE)
