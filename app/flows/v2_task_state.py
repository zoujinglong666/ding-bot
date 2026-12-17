# -*- coding: utf-8 -*-
"""V2 跨轮任务状态。

按 (会话 ID, 用户 ID) 隔离：同群其他人的消息不能接走当前任务。
状态只保存可核验的引用（构建号、证据编号、投递指纹），不保存日志原文。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field

from app.agent_core.semantic_labels import SemanticPattern
from app.agent_core.turn_state import StateDict

FOLLOWUP_RE = SemanticPattern("task_followup", ("yes",), min_score=0.55)
NEW_TASK_RE = SemanticPattern("task_new", ("yes",), min_score=0.55)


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


def _key_str(chat_id: str, user_id: str) -> str:
    """(会话, 用户) 二元组 → StateDict 的稳定字符串键。"""
    return json.dumps([str(chat_id or ""), str(user_id or "")], ensure_ascii=False)


def _to_state(data: dict | None) -> TaskState | None:
    """StateDict 里的 JSON dict 还原成 TaskState（key 从 list 转回 tuple）。"""
    if not data:
        return None
    row = dict(data)
    row["key"] = tuple(row.get("key") or ())
    return TaskState(**row)


class TaskStore:
    """V2 任务表：统一落在 StateDict（sqlite + TTL + 锁），多实例/多 worker 共享。

    本类不再持有自己的 dict、锁与过期判断；复合读-改-写复用 StateDict.locked()，
    TTL 由 StateDict 统一裁决。公开 API 与旧实现完全一致，调用方无需改动。
    """

    def __init__(self, ttl_seconds: int | None = None, db_path: str | None = None):
        self.ttl = int(ttl_seconds or os.getenv("V2_TASK_TTL_SECONDS", "1800") or 1800)
        self._store = StateDict("v2_task", db_path=db_path)

    @staticmethod
    def make_key(chat_id: str, user_id: str) -> tuple[str, str]:
        # sender_open_dingtalk_id 缺失时退回昵称，至少保证同群不同人不串任务
        return (str(chat_id or ""), str(user_id or ""))

    def _load(self, key: tuple[str, str]) -> TaskState | None:
        return _to_state(self._store.get(_key_str(*key)))

    def _save(self, state: TaskState) -> None:
        self._store.set(_key_str(*state.key), asdict(state), ttl=self.ttl)

    def get(self, chat_id: str, user_id: str) -> TaskState | None:
        return self._load(self.make_key(chat_id, user_id))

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
        state = TaskState(key=key, category=category, created_at=now, updated_at=now,
                          turns=[str(question or "")[:500]])
        with self._store.locked():
            self._save(state)
        return state

    def update(self, state: TaskState, **fields) -> TaskState:
        with self._store.locked():
            for name, value in fields.items():
                if hasattr(state, name):
                    setattr(state, name, value)
            state.updated_at = time.time()
            self._save(state)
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
        with self._store.locked():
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
            self._save(state)
            return True

    def mark_delivery(self, state: TaskState, receipt: str, ok: bool) -> dict:
        """成功才解锁；超时/失败一律锁住，后续消息不会触发重复投递。"""
        with self._store.locked():
            delivery = dict(state.delivery)
            delivery.update({
                "receipt": receipt,
                "receipt_ok": bool(ok),
                "locked": not ok,
            })
            state.delivery = delivery
            state.updated_at = time.time()
            self._save(state)
            return delivery

    def drop(self, chat_id: str, user_id: str) -> None:
        self._store.pop(_key_str(chat_id, user_id), None)
