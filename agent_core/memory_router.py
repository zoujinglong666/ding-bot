# -*- coding: utf-8 -*-
"""Memory Router：把记忆读写收口为 recall / write / forget 三类操作。"""
from __future__ import annotations

from typing import Any

from .journal import emit


class MemoryRouter:
    def __init__(self, store: Any):
        self.store = store

    def recall(self, namespace: str, query: str = "", limit: int = 5) -> list[dict]:
        items = self.store.recall(namespace, query=query, limit=limit) or []
        emit("memory.recall", namespace=namespace, query=query[:80], count=len(items))
        return items

    def write(self, namespace: str, kind: str, topic: str, content: str,
              scope: str = "", source: str = "", created_by: str = "") -> str:
        cid = self.store.save_candidate(
            namespace, kind, topic, content,
            scope=scope, source=source, actor=created_by,
        )
        emit("memory.write_candidate", namespace=namespace, kind=kind, candidate_id=cid)
        return cid

    def forget(self, namespace: str, atom_id: str, actor: str = "") -> tuple[bool, str]:
        """当前 MemoryStore 不提供硬删除；这里只记录审计，避免误删事实源。"""
        emit("memory.forget_requested", namespace=namespace, atom_id=atom_id, actor=actor)
        return False, "当前存储策略不支持直接删除记忆，已记录审计；请用新结论替代。"
