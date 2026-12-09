# -*- coding: utf-8 -*-
"""Dreaming：离线巩固记忆。

参考 Anthropic《The Components of Agent Memory》：
transcript 是 ground truth；会话内只做即时标记，空闲时回看 transcript，
纠正错误、合并重复、反思出程序性规则、给陈旧记忆设置有效期。

本模块只做确定性巩固，不额外调用模型；需要 LLM 反思时可在 reflect() 处扩展。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import defaultdict
from pathlib import Path

from .journal import emit

from .state_paths import state_path

ROOT = Path(__file__).resolve().parent.parent
LOG_DB = state_path("agent_logs.sqlite", "AGENT_LOG_DB")
DECAY_DAYS = float(os.getenv("DREAM_DECAY_DAYS", "30") or 30)
SLOW_MS = int(os.getenv("DREAM_SLOW_MS", "15000") or 15000)
MAX_CORPUS_CHARS = 200000

_SALIENT_EVENTS = {
    "tool.failed", "turn.completed", "proactive.feedback", "tool.called",
    "memory.conflict", "memory.forget_requested",
}


def _norm(text: object) -> str:
    return str(text or "").strip()


def _bigrams(text: str) -> set[str]:
    import re
    grams: set[str] = set()
    for token in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]+", (text or "").lower()):
        if len(token) <= 2:
            grams.add(token)
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


def _payload_namespace(payload: dict) -> str:
    for key in ("namespace", "chat_id", "conversation_id"):
        value = _norm(payload.get(key))
        if value:
            return value
    return ""


def _load_events(since_id: int, namespace: str, limit: int) -> list[dict]:
    if not LOG_DB.exists():
        return []
    conn = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    placeholders = ",".join("?" for _ in _SALIENT_EVENTS)
    try:
        rows = conn.execute(
            "SELECT id, ts, event, trace_id, payload FROM journal_events "
            f"WHERE id>? AND event IN ({placeholders}) ORDER BY id ASC LIMIT ?",
            [since_id, *_SALIENT_EVENTS, max(1, min(int(limit), 5000))],
        ).fetchall()
    finally:
        conn.close()
    events: list[dict] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except (json.JSONDecodeError, TypeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        ns = _payload_namespace(payload)
        if namespace and ns and ns != namespace:
            continue
        events.append({
            "id": int(row["id"]), "ts": row["ts"], "event": row["event"],
            "trace_id": row["trace_id"], "payload": payload,
        })
    return events


def _episode_from_event(evt: dict) -> dict | None:
    name, p = evt["event"], evt["payload"]
    trace = _norm(evt.get("trace_id"))
    if name == "tool.failed":
        tool = _norm(p.get("tool"))
        reason = _norm(p.get("reason") or p.get("error"))[:160]
        return {"kind": "failure", "summary": f"工具 {tool} 失败：{reason}",
                "detail": {"tool": tool, "reason": reason}, "salience": 0.75,
                "evidence_refs": [trace] if trace else []}
    if name == "turn.completed":
        error = _norm(p.get("error"))
        latency = int(p.get("latency_ms") or 0)
        if error:
            return {"kind": "failure", "summary": f"任务失败：{error[:160]}",
                    "detail": {"intent": _norm(p.get("intent")), "latency_ms": latency},
                    "salience": 0.8, "evidence_refs": [trace] if trace else []}
        if latency >= SLOW_MS:
            return {"kind": "slow", "summary": f"慢请求 {latency}ms：{_norm(p.get('intent'))}",
                    "detail": {"latency_ms": latency, "tools": p.get("tools") or []},
                    "salience": 0.5, "evidence_refs": [trace] if trace else []}
        return None
    if name == "proactive.feedback":
        feedback = _norm(p.get("feedback") or p.get("reason"))[:160]
        return {"kind": "feedback", "summary": f"主动发言反馈：{feedback}",
                "detail": dict(p), "salience": 0.6,
                "evidence_refs": [trace] if trace else []}
    if name == "tool.called" and p.get("side_effects"):
        tool = _norm(p.get("tool"))
        return {"kind": "decision", "summary": f"执行写操作：{tool}",
                "detail": {"tool": tool}, "salience": 0.5,
                "evidence_refs": [trace] if trace else []}
    if name == "memory.forget_requested":
        return {"kind": "feedback", "summary": "用户请求遗忘记忆",
                "detail": dict(p), "salience": 0.7,
                "evidence_refs": [trace] if trace else []}
    return None


def _validate_atoms(store, namespace: str, corpus: str, dry_run: bool) -> dict:
    import_agent_bigrams = _bigrams(corpus[-MAX_CORPUS_CHARS:])
    counts = {"validated": 0, "needs_review": 0, "skipped": 0}
    for atom in store.dream_atoms(namespace):
        if atom.get("dream_state") == "validated":
            counts["skipped"] += 1
            continue
        overlap = bool(_bigrams(atom["content"]) & import_agent_bigrams)
        inference = (atom.get("assertion_type") == "model_inference"
                     or atom.get("confidence") == "unverified")
        state = "needs_review" if inference and not overlap else (
            "validated" if overlap else "none")
        if state == "none":
            counts["skipped"] += 1
            continue
        if not dry_run:
            store.set_atom_state(
                atom["id"], state, actor="dream",
                reason="对照 transcript 校验记忆是否仍被证据支持")
        counts[state] += 1
    return counts


def _reflect(store, namespace: str, episodes: list[tuple[str, dict]], dry_run: bool) -> int:
    """从重复的失败/反馈中反思出程序性规则（provisional，需管理员验证）。"""
    groups: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for eid, ep in episodes:
        if ep["kind"] not in {"failure", "conflict", "feedback"}:
            continue
        key = ep["summary"][:12]
        groups[key].append((eid, ep))
    created = 0
    for trigger, items in groups.items():
        if len(items) < 2:
            continue
        refs = [trace for eid, ep in items for trace in ep["evidence_refs"]][:10]
        rule = (f"遇到「{trigger}」类问题时，先用 transcript/工具结果核验再行动；"
                "同类失败反复出现时切换确定性路径或向用户澄清，不要重复触发。")
        if not dry_run:
            store.save_procedure(
                namespace, trigger, rule, evidence_refs=refs,
                source_kind="dream_provisional", salience=0.6, actor="dream")
        created += 1
    return created


def _decay(store, namespace: str, dry_run: bool) -> int:
    now = time.time()
    changed = 0
    for atom in store.dream_atoms(namespace):
        age_days = (now - float(atom.get("updated_at_ts") or 0)) / 86400.0
        if age_days < DECAY_DAYS:
            continue
        if atom.get("access_count"):
            continue
        if str(atom.get("confidence")) not in {"asserted", "unverified"}:
            continue
        if not dry_run:
            store.set_atom_state(atom["id"], "stale", actor="dream",
                                 reason=f"超过 {DECAY_DAYS:g} 天未被访问")
            store.set_valid_until(
                atom["id"], now + 30 * 86400, actor="dream",
                reason="陈旧且低置信记忆进入 30 天观察期")
        changed += 1
    return changed


def dream(store, namespace: str = "", dry_run: bool = False,
          max_events: int = 500) -> dict:
    """执行一次离线巩固，返回可审计的报告。"""
    since_id = store.dream_watermark(namespace)
    events = _load_events(since_id, namespace, max_events)
    corpus = "\n".join(
        json.dumps(e["payload"], ensure_ascii=False) for e in events)
    saved: list[tuple[str, dict]] = []
    for evt in events:
        info = _episode_from_event(evt)
        if not info:
            continue
        if dry_run:
            saved.append(("dry-" + str(evt["id"]), info))
        else:
            eid = store.save_episode(
                namespace or _payload_namespace(evt["payload"]),
                info["kind"], info["summary"], detail=info["detail"],
                evidence_refs=info["evidence_refs"], salience=info["salience"],
                actor="dream", source_ref=str(evt["id"]))
            saved.append((eid, info))
    validation = _validate_atoms(store, namespace, corpus, dry_run)
    merged = 0 if dry_run else store.dedupe_atoms(namespace, actor="dream")
    procedures = _reflect(store, namespace, saved, dry_run)
    decayed = _decay(store, namespace, dry_run)
    watermark = events[-1]["id"] if events else since_id
    if not dry_run and watermark > since_id:
        store.dream_watermark(namespace, watermark)
    report = {
        "dry_run": bool(dry_run), "since_id": since_id, "watermark": watermark,
        "events_scanned": len(events), "episodes_saved": len(saved),
        "validation": validation, "atoms_merged": merged,
        "procedures_created": procedures, "atoms_decayed": decayed,
    }
    if not dry_run:
        emit("memory.dream", namespace=namespace, **report)
    return report
