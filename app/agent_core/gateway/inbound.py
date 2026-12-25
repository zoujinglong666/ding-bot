# -*- coding: utf-8 -*-
"""接入网关层：群白名单、事件快筛、触发词与入队前清洗。"""
from __future__ import annotations

import re
from collections.abc import Callable


class InboundGateway:
    def __init__(
        self,
        group_ids: list[str],
        robot_name: str,
        same_group: Callable[[str, str], bool],
        mark_seen: Callable[[str], bool],
        quoted_question: Callable[[str, dict], str],
        extract_question: Callable[[str], str | None],
        clean_text: Callable[[str], str],
        is_redpacket_msg: Callable[[dict], bool],
        skip_senders: list[str] | None = None,
        proxy_chat: bool = False,
        bound_group: str | None = None,
        fixed_command: Callable[[str], str] | None = None,
        accepts_reply: Callable[[dict, str], bool] | None = None,
        is_bot_evt: Callable[[dict], bool] | None = None,
        session_activate: Callable[[dict], object] | None = None,
        session_followup: Callable[[dict], bool] | None = None,
        mentions_others_only: Callable[[str], bool] | None = None,
    ):
        self.group_ids = group_ids or []
        self.robot_name = robot_name
        self.same_group = same_group
        self.mark_seen = mark_seen
        self.quoted_question = quoted_question
        self.extract_question = extract_question
        self.clean_text = clean_text
        self.is_redpacket_msg = is_redpacket_msg
        self.skip_senders = skip_senders or []
        self.proxy_chat = proxy_chat
        self.bound_group = bound_group
        self.fixed_command = fixed_command
        # 上一条消息里机器人问过「确认吗」：该用户回一句纯应答即可，不必再 @。
        self.accepts_reply = accepts_reply
        # 机器人发送者判定（群成员 bots 分桶 + 稳定 ID，昵称改名也拦得住）。
        # 配置名单 skip_senders 只是兜底；同行过滤的权威判定在这里统一做。
        self.is_bot_evt = is_bot_evt
        # 会话式触发（唯一裁决在 conversation_session）：正文 @ 机器人才开启/续期会话，
        # 活跃会话内同一用户在同一群追问免 @。这里只调用回调，不重复解释状态。
        self.session_activate = session_activate
        self.session_followup = session_followup
        # 只 @ 别人（没有任何 @ 指向本机器人）时不得被活跃会话误触发。
        self.mentions_others_only = mentions_others_only

    def is_group_allowed(self, cid: str) -> bool:
        if self.bound_group is None:
            return True
        if self.group_ids:
            return any(self.same_group(cid, gid) for gid in self.group_ids)
        return self.same_group(cid, self.bound_group)

    def bind_group(self, cid: str) -> str | None:
        if len(self.group_ids) <= 1 and self.bound_group is None and cid:
            self.bound_group = cid
        return self.bound_group

    def fast_path_ok(self, evt: dict) -> tuple[bool, str | None]:
        if not self.mark_seen(evt.get("event_id", "")):
            return False, None
        sender = str(evt.get("sender") or "")
        if self.robot_name in sender or any(s in sender for s in self.skip_senders):
            return False, None
        # 同行过滤（唯一归属点）：机器人发的消息一律不回应——哪怕正文里有
        # 文字 @ 我（别的机器人的评测/引用里常带「@智能小助手2 你来回答」，
        # 2026-12-17 t884a4c84 因此把 biu++ 的长文当问题回了「请补充：具体人名」）。
        # 判定依据群成员 bots 分桶 + 稳定 ID，不依赖昵称子串。
        if self.is_bot_evt is not None and self.is_bot_evt(evt):
            if self.robot_name in str(evt.get("content") or ""):
                print(f"[PEER-SKIP] 机器人消息含文字@已过滤: {sender[:24]}")
            return False, None
        content = str(evt.get("content") or "")
        # 待确认写操作的应答：该用户刚被问过「确认吗」，回一句「确认/取消」就够，
        # 不必再 @ 机器人。判断只在 app.agent_core.pending_action，入口层不自己造词表。
        if self.accepts_reply is not None and self.accepts_reply(evt, content):
            return True, self.quoted_question(self.clean_text(content), evt)
        # 关键：是否触发只看「当前消息正文」。引用/回复的原消息里即使含 @机器人，
        # 也不能把本条消息当成新一轮 @ 触发，否则回复任何含 @ 的历史消息都会自触发。
        # 引用原文只在确定要处理之后，由 quoted_question 前置到问题里。
        question = self.extract_question(content)
        if question is None:
            # 固定命令（如「打卡」）不需要 @ 机器人：它是无副作用的只读指令，
            # 整句纯指令才命中，避免把群里的普通发言都惊动起来。固定命令优先于
            # 活跃会话追问（不把命令标成 followup，也不因会话而改变处置）。
            fixed = self.fixed_command(content) if self.fixed_command else ""
            if fixed:
                return True, fixed
            if self.mentions_others_only is not None and self.mentions_others_only(content):
                return False, None
            # 活跃会话内同一用户同群追问：免 @，但必须在该用户自己的活跃会话里。
            if self.session_followup is not None and self.session_followup(evt):
                evt["_session_trigger"] = "followup"
                return True, self.quoted_question(self.clean_text(content), evt)
            if not (self.proxy_chat and (self.group_ids or self.bound_group)):
                return False, None
            cleaned = self.clean_text(content)
            if not cleaned.replace("[媒体]", "").strip():
                return False, None
            if any(f"@{s}" in content for s in self.skip_senders):
                return False, None
            if not re.search(r"[\u4e00-\u9fa5A-Za-z0-9]", cleaned):
                return False, None
            if self.is_redpacket_msg(evt):
                return False, None
            return True, self.quoted_question(cleaned, evt)
        # 正文确实 @ 了机器人：开启/续期会话，并把引用上下文拼到问题前。
        if self.session_activate is not None:
            self.session_activate(evt)
            evt["_session_trigger"] = "mention"
        return True, self.quoted_question(question, evt)
