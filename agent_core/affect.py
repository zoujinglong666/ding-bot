# -*- coding: utf-8 -*-
"""情感状态层：持久、衰减、可追溯的情绪向量。

第二阶段只做数据层，不碰主链路、不接 LLM：
- 情绪增量由调用方显式提供（后续阶段由状态 + LLM 决策产生），
  避免用固定规则把「夸我/骂我」硬编码成数值。
- 当前状态 = 基线 + Σ(增量 × 指数衰减因子)，读时计算，不落快照。
- 每条增量带 source / evidence，与触发事件关联，可审计、可回放。

维度设计：
  valence   愉悦度      [-1, 1]   基线 0    半衰期 6h
  arousal   唤醒度      [ 0, 1]   基线 0.3  半衰期 30min
  tension   紧张度      [ 0, 1]   基线 0.1  半衰期 2h
  curiosity 好奇度      [ 0, 1]   基线 0.4  半衰期 12h
  grudge    小情绪      [ 0, 1]   基线 0    半衰期 24h
  affection 对某人亲近度 [-1, 1]   基线 0    半衰期 30d（逐人，actor 为对方）
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .state_paths import state_path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "affect.sqlite"
_LOCK = threading.RLock()
_INITIALIZED: set[str] = set()

HOUR = 3600
DAY = 24 * HOUR

DIMENSIONS: dict[str, dict[str, float]] = {
    "valence": {"baseline": 0.0, "min": -1.0, "max": 1.0, "half_life": 6 * HOUR},
    "arousal": {"baseline": 0.3, "min": 0.0, "max": 1.0, "half_life": 30 * 60},
    "tension": {"baseline": 0.1, "min": 0.0, "max": 1.0, "half_life": 2 * HOUR},
    "curiosity": {"baseline": 0.4, "min": 0.0, "max": 1.0, "half_life": 12 * HOUR},
    "grudge": {"baseline": 0.0, "min": 0.0, "max": 1.0, "half_life": DAY},
    "affection": {"baseline": 0.0, "min": -1.0, "max": 1.0, "half_life": 30 * DAY},
}

PERSON_DIMENSIONS = frozenset({"affection"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS affect_deltas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    dimension TEXT NOT NULL,
    delta REAL NOT NULL,
    half_life_sec REAL NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_affect_lookup
    ON affect_deltas(chat_id, actor, dimension, ts);
CREATE INDEX IF NOT EXISTS idx_affect_ts ON affect_deltas(ts);
"""


def _db_path() -> str:
    return str(state_path("affect.sqlite", "AFFECT_DB"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if path not in _INITIALIZED:
        with _LOCK:
            conn.executescript(_SCHEMA)
            conn.commit()
            _INITIALIZED.add(path)
    return conn


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _validate_dimension(dimension: str) -> str:
    name = str(dimension or "")
    if name not in DIMENSIONS:
        raise ValueError(
            f"未知情绪维度 {name}；可用：{', '.join(sorted(DIMENSIONS))}")
    return name


def decay_factor(elapsed_sec: float, half_life_sec: float) -> float:
    """指数衰减因子：半衰期后恰好剩余 0.5；负时间按 0 计（防时钟回拨）。"""
    elapsed = max(0.0, float(elapsed_sec))
    half_life = float(half_life_sec)
    if half_life <= 0:
        raise ValueError("half_life_sec 必须为正数")
    return 0.5 ** (elapsed / half_life)


def record_delta(chat_id: str, dimension: str, delta: float, *,
                 actor: str = "", half_life_sec: float | None = None,
                 source: str = "", evidence: dict[str, Any] | None = None,
                 ts: float | None = None) -> int:
    """写入一条情绪增量并返回 id。

    actor 为空表示群级氛围；affection 维度必须给 actor（对谁亲近）。
    """
    name = _validate_dimension(dimension)
    if name in PERSON_DIMENSIONS and not str(actor or "").strip():
        raise ValueError(f"维度 {name} 必须指定 actor")
    value = float(delta)
    if not math.isfinite(value):
        raise ValueError("delta 必须是有限数值")
    half_life = (float(half_life_sec) if half_life_sec is not None
                 else float(DIMENSIONS[name]["half_life"]))
    if half_life <= 0:
        raise ValueError("half_life_sec 必须为正数")
    moment = float(ts) if ts is not None else time.time()
    payload = json.dumps(evidence or {}, ensure_ascii=False, default=str)
    with _LOCK, _connect() as conn:
        cur = conn.execute(
            "INSERT INTO affect_deltas(chat_id,actor,dimension,delta,half_life_sec,"
            "source,evidence,ts) VALUES(?,?,?,?,?,?,?,?)",
            (str(chat_id or ""), str(actor or ""), name, value, half_life,
             str(source or ""), payload, moment),
        )
        return int(cur.lastrowid)


def apply_trigger(trigger: Any, deltas: dict[str, float], *,
                  actor: str = "", source: str = "trigger") -> list[int]:
    """把触发事件与它引发的情绪增量关联记录，evidence 里保留 trigger 溯源。

    trigger 可为 TriggerEvent 或 dict；deltas 为 {维度: 增量}。
    不自动推断增量——语义判断留给后续决策层，这里只负责留痕。
    """
    if isinstance(trigger, dict):
        info = dict(trigger)
    else:
        info = {
            "kind": getattr(trigger, "kind", ""),
            "source": getattr(trigger, "source", ""),
            "chat_id": getattr(trigger, "chat_id", ""),
            "actor": getattr(trigger, "actor", ""),
            "salience": getattr(trigger, "salience", 0.5),
            "ts": getattr(trigger, "ts", ""),
            "evidence": dict(getattr(trigger, "evidence", {}) or {}),
        }
    if not isinstance(deltas, dict) or not deltas:
        return []
    chat_id = str(info.get("chat_id") or "")
    target = str(actor or info.get("actor") or "")
    evidence = {
        "trigger_kind": info.get("kind", ""),
        "trigger_source": info.get("source", ""),
        "trigger_ts": info.get("ts", ""),
        "trigger_salience": info.get("salience", 0.5),
        "trigger_evidence": info.get("evidence", {}),
    }
    ids: list[int] = []
    for dimension, delta in deltas.items():
        ids.append(record_delta(
            chat_id, dimension, delta,
            actor=target if dimension in PERSON_DIMENSIONS else "",
            source=source, evidence=evidence,
        ))
    return ids


def current_state(chat_id: str, actor: str = "",
                  now: float | None = None) -> dict[str, float]:
    """读当前情绪向量：基线 + Σ(增量 × 衰减)，每维 clamp 到合法区间。"""
    moment = float(now) if now is not None else time.time()
    target = str(actor or "")
    result: dict[str, float] = {}
    with _LOCK, _connect() as conn:
        for name, cfg in DIMENSIONS.items():
            value = float(cfg["baseline"])
            rows = conn.execute(
                "SELECT delta, half_life_sec, ts FROM affect_deltas "
                "WHERE chat_id=? AND actor=? AND dimension=?",
                (str(chat_id or ""), target if name in PERSON_DIMENSIONS else "", name),
            ).fetchall()
            for row in rows:
                factor = decay_factor(moment - float(row["ts"]),
                                      float(row["half_life_sec"]))
                value += float(row["delta"]) * factor
            result[name] = round(_clamp(value, float(cfg["min"]),
                                        float(cfg["max"])), 4)
    return result


def snapshot(chat_id: str, actors: list[str] | None = None,
             now: float | None = None) -> dict[str, Any]:
    """一次性导出群级情绪 + 逐人亲近度，供决策层消费。"""
    moment = float(now) if now is not None else time.time()
    state = current_state(chat_id, now=moment)
    relations: dict[str, dict[str, float]] = {}
    for person in actors or []:
        person = str(person or "").strip()
        if not person or person in relations:
            continue
        personal = current_state(chat_id, actor=person, now=moment)
        relations[person] = {name: personal[name] for name in PERSON_DIMENSIONS}
    return {
        "chat_id": str(chat_id or ""),
        "mood": {k: v for k, v in state.items() if k not in PERSON_DIMENSIONS},
        "relations": relations,
        "computed_at": moment,
    }


def recent_deltas(chat_id: str = "", limit: int = 50,
                  dimension: str = "") -> list[dict[str, Any]]:
    """审计入口：读回最近写入的增量。"""
    size = int(max(1, min(int(limit), 500)))
    clauses: list[str] = []
    params: list[Any] = []
    if chat_id:
        clauses.append("chat_id=?")
        params.append(str(chat_id))
    if dimension:
        clauses.append("dimension=?")
        params.append(_validate_dimension(dimension))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(size)
    try:
        with _LOCK, _connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM affect_deltas {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
    except sqlite3.Error:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["evidence"] = json.loads(item.get("evidence") or "{}")
        except (ValueError, TypeError):
            item["evidence"] = {}
        out.append(item)
    return out
