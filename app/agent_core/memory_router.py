# -*- coding: utf-8 -*-
"""Memory Router：把分层记忆读写收口为统一 API。

分层（参考 Anthropic《The Components of Agent Memory》）：
- semantic：MemoryStore.atoms，已审核事实/偏好/决定/任务
- episodic：MemoryStore.episodes，dreaming 从 transcript 抽取的显著事件
- procedural：MemoryStore.procedures，反复失败后反思出的操作规则
- working：session.py / histories.json，仍由主链直接管理，不在本 Router 持久化

Router 同时负责：召回审计、软删除（遗忘）、顶层 index 编译。
"""
from __future__ import annotations

import time
from typing import Any

from .journal import emit
import contextlib


class MemoryRouter:
    def __init__(self, store: Any):
        self.store = store

    def recall(self, namespace: str, query: str = "", limit: int = 5) -> list[dict]:
        """兼容旧接口：只返回已审核语义记忆。"""
        started = time.perf_counter()
        stats: dict = {}
        items = self.store.recall(
            namespace, query=query, limit=limit, stats=stats) or []
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        emit("memory.recall", namespace=namespace, query=query[:80],
             count=len(items), layer="semantic", latency_ms=latency_ms,
             keyword_backend=stats.get("keyword_backend", ""),
             embedding_backend=stats.get("embedding_backend", ""))
        return items

    def recall_layers(self, namespace: str, query: str = "",
                      limit: int = 5) -> dict[str, list[dict]]:
        """按层召回；程序性规则最多 3 条，避免顶层注入膨胀。"""
        started = time.perf_counter()
        stats: dict = {}
        atoms = self.store.recall(
            namespace, query=query, limit=limit, stats=stats) or []
        episodes = []
        procedures = []
        with contextlib.suppress(AttributeError, TypeError):
            episodes = self.store.recall_episodes(
                namespace, query=query, limit=max(1, min(limit, 3))) or []
        with contextlib.suppress(AttributeError, TypeError):
            procedures = self.store.recall_procedures(
                namespace, query=query, limit=3) or []
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        emit("memory.recall", namespace=namespace, query=query[:80],
             atoms=len(atoms), episodes=len(episodes), procedures=len(procedures),
             latency_ms=latency_ms,
             keyword_backend=stats.get("keyword_backend", ""),
             embedding_backend=stats.get("embedding_backend", ""),
             routes=stats.get("routes", {}))
        return {"atoms": atoms, "episodes": episodes, "procedures": procedures}

    def write(self, namespace: str, kind: str, topic: str, content: str,
              scope: str = "", source: str = "", created_by: str = "",
              source_kind: str = "user_statement", salience: float = 0.5,
              evidence_refs: list[str] | None = None,
              confidence: str = "asserted",
              anchor: str = "", evidence: list[dict] | None = None) -> str:
        cid = self.store.save_candidate(
            namespace, kind, topic, content,
            scope=scope, source=source, actor=created_by,
            evidence_refs=evidence_refs, confidence=confidence,
            source_kind=source_kind, salience=salience,
            anchor=anchor, evidence=evidence,
        )
        emit("memory.write_candidate", namespace=namespace, kind=kind,
             candidate_id=cid, source_kind=source_kind)
        return cid

    def forget(self, namespace: str, atom_id: str, actor: str = "",
               kind: str = "atom") -> tuple[bool, str]:
        """软删除：保留证据与审计，不物理抹除事实源。"""
        ok, msg = self.store.forget(kind, atom_id, actor=actor,
                                    reason="通过 MemoryRouter 请求遗忘")
        emit("memory.forget", namespace=namespace, kind=kind,
             item_id=atom_id, actor=actor, ok=ok)
        return ok, msg

    def compile_context(self, namespace: str, query: str = "",
                        limit: int = 5) -> str:
        """编译顶层记忆索引：只放少量高价值条目，下层按需检索。"""
        layers = self.recall_layers(namespace, query=query, limit=limit)
        lines: list[str] = []
        for proc in layers["procedures"]:
            lines.append(f"[规则/{proc['confidence']}] {proc['trigger']}：{proc['rule']}")
        for ep in layers["episodes"]:
            lines.append(f"[经历/{ep['kind']}] {ep['summary']}")
        for atom in layers["atoms"]:
            meta = []
            if atom.get("source"):
                meta.append("来源：" + str(atom["source"])[:60])
            if atom.get("updated_at"):
                meta.append("更新：" + str(atom["updated_at"])[:16])
            tail = f"（{'；'.join(meta)}）" if meta else ""
            lines.append(f"[{atom['kind']}] {atom['content']}{tail}")
        if not lines:
            return ""
        # 顶层上限：参考 Claude Code auto memory 的 200 行 / 25KB 口径。
        rendered = "\n".join(lines[:20])
        return rendered[:25000]
