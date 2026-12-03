# -*- coding: utf-8 -*-
"""V2 跨轮任务状态。

按 (会话 ID, 用户 ID) 隔离：同群其他人的消息不能接走当前任务。
状态只保存可核验的引用（构建号、证据编号、投递指纹），不保存日志原文。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from threading import RLock

from agent_core.rules import get as get_rule

FOLLOWUP_RE = get_rule("task_followup")
NEW_TASK_RE = get_rule("task_new")


@dataclass
class TaskState:
    """一轮任务的当前状态。selected_object 是跨轮接续的唯一锚点。"""

    key: tuple[str, str]
    category: str
    created_at: float
    updated_at: float
    selected_object: dict | None = None
    candidates: list[dict] = field(default_factory=list)
    constraints: dict = field(default_factory=dict)
    evidence: list[dict] = field(default_factory=list)
    pending_info: list[str] = field(default_factory=list)
    delivery: dict = field(default_factory=dict)
    status: str = "active"
    turns: list[str] = field(default_factory=list)

    def snapshot(self) -> dict:
        return {
            "chat_id": self.key[0],
            "user_id": self.key[1],
            "category": self.category,
            "status": self.status,
            "selected_object": dict(self.selected_object or {}),
            "constraints": dict(self.constraints),
            "evidence": [dict(e) for e in self.evidence],
            "pending_info": list(self.pending_info),
            "delivery": dict(self.delivery),
            "turns": list(self.turns),
        }


class TaskStore:
    """进程内任务表；生产重启后丢失是安全降级（不会误投递）。"""

    def __init__(self, ttl_seconds: int | None = None):
        self.ttl = int(ttl_seconds or os.getenv("V2_TASK_TTL_SECONDS", "1800") or 1800)
        self._states: dict[tuple[str, str], TaskState] = {}
        self._lock = RLock()

    @staticmethod
    def make_key(chat_id: str, user_id: str) -> tuple[str, str]:
        # sender_open_dingtalk_id 缺失时退回昵称，至少保证同群不同人不串任务
        return (str(chat_id or ""), str(user_id or ""))

    def _alive(self, state: TaskState) -> bool:
        return time.time() - state.updated_at <= self.ttl

    def get(self, chat_id: str, user_id: str) -> TaskState | None:
        key = self.make_key(chat_id, user_id)
        with self._lock:
            state = self._states.get(key)
            if state is None:
                return None
            if not self._alive(state):
                self._states.pop(key, None)
                return None
            return state

    def resolve_turn(self, chat_id: str, user_id: str, question: str) -> tuple[TaskState | None, str]:
        """判断这条消息是「补充当前任务」还是「开始新任务」。

        返回 (命中的任务或 None, 'followup' | 'new')。
        只有同一会话、同一用户的任务可被接续。
        """
        state = self.get(chat_id, user_id)
        if state is None or state.status == "done":
            return None, "new"
        q = (question or "").strip()
        follow = bool(FOLLOWUP_RE.search(q))
        fresh = bool(NEW_TASK_RE.search(q))
        if follow and not (fresh and len(q) > 24):
            return state, "followup"
        if fresh:
            return None, "new"
        if len(q) <= 12:
            return state, "followup"
        return None, "new"

    def start(self, chat_id: str, user_id: str, category: str, question: str) -> TaskState:
        """开启新任务：覆盖同一 key 的旧状态，避免沿用上一次的构建号。"""
        key = self.make_key(chat_id, user_id)
        now = time.time()
        with self._lock:
            state = TaskState(key=key, category=category, created_at=now, updated_at=now,
                              turns=[str(question or "")[:500]])
            self._states[key] = state
            return state

    def update(self, state: TaskState, **fields) -> TaskState:
        with self._lock:
            for name, value in fields.items():
                if hasattr(state, name):
                    setattr(state, name, value)
            state.updated_at = time.time()
            self._states[state.key] = state
            return state

    def append_turn(self, state: TaskState, question: str) -> None:
        turns = list(state.turns) + [str(question or "")[:500]]
        self.update(state, turns=turns[-10:])

    def append_evidence(self, state: TaskState, evidence: dict) -> list[dict]:
        entries = [dict(e) for e in state.evidence]
        entries.append(dict(evidence))
        self.update(state, evidence=entries)
        return entries

    def claim_delivery(self, state: TaskState, fingerprint: str) -> bool:
        """写操作投递占位：同一指纹或投递状态未知的任务不再重试。"""
        with self._lock:
            delivery = dict(state.delivery)
            if delivery.get("locked") or delivery.get("fingerprint") == fingerprint:
                return False
            delivery.update({
                "fingerprint": fingerprint,
                "attempts": int(delivery.get("attempts", 0)) + 1,
                "attempted": True,
            })
            state.delivery = delivery
            state.updated_at = time.time()
            return True

    def mark_delivery(self, state: TaskState, receipt: str, ok: bool) -> dict:
        """成功才解锁；超时/失败一律锁住，后续消息不会触发重复投递。"""
        with self._lock:
            delivery = dict(state.delivery)
            delivery.update({
                "receipt": receipt,
                "receipt_ok": bool(ok),
                "locked": not ok,
            })
            state.delivery = delivery
            state.updated_at = time.time()
            return delivery

    def drop(self, chat_id: str, user_id: str) -> None:
        with self._lock:
            self._states.pop(self.make_key(chat_id, user_id), None)
