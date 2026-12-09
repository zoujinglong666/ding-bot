# -*- coding: utf-8 -*-
"""发言决策层：风险敏感（PRISM 式）的主动发言决策。

从「LLM 二元判断」升级为「概率 + 不确定性 + 场景成本」三层决策：

  1. 场景成本：不同触发的误报成本 C_FP（打扰群聊）与漏报成本 C_FN（该说没说）不同。
     - direct（被点名/问/骂）C_FN 极高 → 发言阈值 q* 极低，几乎必回
     - clock（定时播报）C_FP 高 → 阈值高，宁可不说
     q* = C_FP / (C_FP + C_FN)

  2. 模型输出 q（该说的概率）与 U（不确定性），不再是二元 speak。

  3. deliberation：q 接近阈值（|q-q*| < BAND）或 U 高时，触发二次复核，
     专查误触发风险，避免一次拍板导致的「被骂不回」或「乱插话」。

全程写 speak_decisions 表 + Journal，可审计回放；硬约束仍由代码 fail-closed。
规则只守安全边界，行为判断交给 状态 + 概率 + 成本，不用题型正则。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from collections.abc import Awaitable, Callable

from . import feedback as feedback_mod
from .journal import emit as journal_emit
from .json_extract import extract_json_obj
from .state_paths import state_path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "speak_gate.sqlite"
_LOCK = threading.RLock()
_INITIALIZED: set[str] = set()

SPEAK = "speak"
DEFER = "defer"
SUPPRESS = "suppress"
ACTIONS = frozenset({SPEAK, DEFER, SUPPRESS})

# 场景分类（成本模型的输入）
SC_DIRECT = "direct"      # 被直接点名/问/骂/回应
SC_ABOUT = "about"        # 第三人称平静谈论
SC_REMINDER = "reminder"  # 定时提醒
SC_CLOCK = "clock"        # 定时播报
SC_DEFAULT = "default"

# 硬约束：只守安全边界，不做行为判断
QUIET_START = os.getenv("SPEAK_QUIET_START", "23:00")
QUIET_END = os.getenv("SPEAK_QUIET_END", "08:00")
DAILY_CAP = int(os.getenv("SPEAK_DAILY_CAP", "6"))
COOLDOWN_SEC = int(os.getenv("SPEAK_COOLDOWN_SEC", "300"))
DEDUP_WINDOW_SEC = int(os.getenv("SPEAK_DEDUP_WINDOW_SEC", "600"))
MIN_SALIENCE = float(os.getenv("SPEAK_MIN_SALIENCE", "0.4"))
LLM_TIMEOUT = float(os.getenv("SPEAK_LLM_TIMEOUT", "6"))

# 风险模型参数
DELIBERATION_BAND = float(os.getenv("SPEAK_DELIBERATION_BAND", "0.18"))
HIGH_UNCERTAINTY = float(os.getenv("SPEAK_HIGH_UNCERTAINTY", "0.55"))


@dataclass(frozen=True)
class ScenarioCost:
    """误报/漏报成本；发言阈值 q* = FP/(FP+FN)。

    FP 高 → 宁可静默（打扰群聊代价大）；FN 高 → 倾向发言（漏掉代价大）。
    """
    fp: float
    fn: float

    @property
    def threshold(self) -> float:
        total = self.fp + self.fn
        return self.fp / total if total > 0 else 1.0


# 场景基线成本（不含上下文加权）
SCENARIO_COSTS: dict[str, ScenarioCost] = {
    SC_DIRECT: ScenarioCost(fp=1.0, fn=10.0),     # q*=0.091
    SC_ABOUT: ScenarioCost(fp=6.0, fn=2.0),       # q*=0.750
    SC_REMINDER: ScenarioCost(fp=1.5, fn=4.0),    # q*=0.273
    SC_CLOCK: ScenarioCost(fp=3.0, fn=1.0),       # q*=0.750
    SC_DEFAULT: ScenarioCost(fp=2.0, fn=2.0),     # q*=0.500
}

# signal 成本乘数：同样的 direct，被骂和被夸的漏报代价完全不同
# 由 relevance 层结构化输出，不做关键词匹配
SIGNAL_COST_MULT: dict[str, tuple[float, float]] = {
    "insult":   (0.6, 2.2),   # 骂我：误报更便宜(回一句不亏)，漏报更贵(不回很怂)
    "question": (1.0, 1.6),   # 提问：漏报贵
    "ack":      (0.8, 1.4),   # 接话：漏报中等偏贵
    "praise":   (0.7, 1.2),   # 被夸：该回应但不强求
    "neutral":  (1.0, 1.0),
}

# 上下文加权系数：成本 = 基线 × signal乘数 × (1 + Σ权重·因子)
CTX_FP_WEIGHTS: dict[str, float] = {
    "group_activity": 0.5,   # 群里热闹时插嘴更打扰
    "recent_speak": 0.8,     # 刚说过话再插嘴更烦
    "off_hours": 0.4,        # 非高峰时段发言更突兀
}
CTX_FN_WEIGHTS: dict[str, float] = {
    "affection": 0.3,        # 亲近的人被冷落更失礼（affection 0~1）
    "directness": 0.5,       # 直接点名不回更失礼
    "unanswered": 0.6,       # 之前漏回过，这次再漏更伤关系
}

# 反馈自动校准：每个 (场景, signal) 桶的 FP/FN 乘数，由真实反馈统计得出
LEARN_FP_WEIGHT = float(os.getenv("SPEAK_LEARN_FP_WEIGHT", "0.4"))
LEARN_FN_WEIGHT = float(os.getenv("SPEAK_LEARN_FN_WEIGHT", "0.6"))
LEARN_MIN_SAMPLES = int(os.getenv("SPEAK_LEARN_MIN_SAMPLES", "3"))

# 场景最低显著度：定时类事件显著度天然低（0.3），不能用统一 0.4 门槛拦死
SCENE_MIN_SALIENCE: dict[str, float] = {
    SC_DIRECT: 0.4, SC_ABOUT: 0.4, SC_REMINDER: 0.2,
    SC_CLOCK: 0.2, SC_DEFAULT: 0.3,
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS speak_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL DEFAULT '',
    trigger_kind TEXT NOT NULL DEFAULT '',
    dedup_key TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    hard_gate TEXT NOT NULL DEFAULT '',
    llm_action TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_speak_chat_time
    ON speak_decisions(chat_id, created_at);
CREATE INDEX IF NOT EXISTS idx_speak_dedup
    ON speak_decisions(dedup_key, created_at);
"""


@dataclass(frozen=True)
class GateContext:
    """本轮决策上下文；由调用方填充，不依赖任何运行时全局状态。"""
    chat_id: str
    now: float | None = None
    work_hours: bool | None = None  # None=按时段自动判断；True/False 显式覆盖
    salience: float = 0.5
    conversational: bool = False  # True=被谈及的实时接话：跳过冷却/日限，只留显著度+去重


@dataclass(frozen=True)
class GateDecision:
    action: str
    reason: str
    hard_gate: str = ""
    llm_action: str = ""
    id: int = 0
    affect: dict[str, float] | None = None
    # 风险决策可审计字段（默认值保证旧调用方兼容）
    scenario: str = SC_DEFAULT
    probability: float = 0.0
    uncertainty: float = 0.0
    threshold: float = 0.5
    cost_fp: float = 0.0
    cost_fn: float = 0.0
    deliberated: bool = False
    final_probability: float = 0.0

    @property
    def speak(self) -> bool:
        return self.action == SPEAK


def _db_path() -> str:
    return str(state_path("speak_gate.sqlite", "SPEAK_GATE_DB"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if path not in _INITIALIZED:
        with _LOCK:
            conn.executescript(_SCHEMA)
            _migrate_schema(conn)
            conn.commit()
            _INITIALIZED.add(path)
    return conn


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """存量库幂等加列（PRISM 审计字段）。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(speak_decisions)")}
    for name, decl in (
        ("scenario", "TEXT NOT NULL DEFAULT 'default'"),
        ("signal", "TEXT NOT NULL DEFAULT 'neutral'"),
        ("probability", "REAL NOT NULL DEFAULT 0"),
        ("uncertainty", "REAL NOT NULL DEFAULT 0"),
        ("threshold", "REAL NOT NULL DEFAULT 0.5"),
        ("cost_fp", "REAL NOT NULL DEFAULT 0"),
        ("cost_fn", "REAL NOT NULL DEFAULT 0"),
        ("deliberated", "INTEGER NOT NULL DEFAULT 0"),
        ("final_probability", "REAL NOT NULL DEFAULT 0"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE speak_decisions ADD COLUMN {name} {decl}")


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour, minute = str(value or "").strip().split(":", 1)
        h, m = int(hour), int(minute)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except (ValueError, TypeError):
        pass
    return 0, 0


def in_quiet_hours(moment: float) -> bool:
    """静默时段判断，支持跨午夜（如 23:00-08:00）。"""
    start_h, start_m = _parse_hhmm(QUIET_START)
    end_h, end_m = _parse_hhmm(QUIET_END)
    start = start_h * 60 + start_m
    end = end_h * 60 + end_m
    local = datetime.fromtimestamp(moment)
    minute = local.hour * 60 + local.minute
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def dedup_key(kind: str, chat_id: str, evidence: dict[str, Any] | None) -> str:
    """同一触发原因在窗口内只决策一次；只取稳定字段，不含时间戳。

    关键是「同一原因」：相关性事件必须用消息正文做键——
    否则「你最近不说话」和「你是傻逼」会被算成同一个 key，
    导致连续的第二句被误当成重复投递而沉默。
    """
    stable = {
        "kind": str(kind or ""),
        "message": str((evidence or {}).get("message") or "")[:120],
        "task": str((evidence or {}).get("task") or ""),
        "text": str((evidence or {}).get("text") or "")[:60],
        "trace_id": str((evidence or {}).get("trace_id") or ""),
    }
    raw = f"{chat_id}|" + json.dumps(stable, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def classify_scenario(trigger: dict[str, Any]) -> str:
    """从触发类型+证据推导场景；这是成本模型的输入，不做文本正则。"""
    kind = str(trigger.get("kind") or "").lower()
    evidence = trigger.get("evidence") or {}
    if kind == "relevance":
        rel = str(evidence.get("relevance") or "").lower()
        return SC_DIRECT if rel == "direct" else SC_ABOUT
    if kind == "reminder":
        return SC_REMINDER
    if kind == "clock":
        return SC_CLOCK
    return SC_DEFAULT


def cost_for(scenario: str, signal: str = "neutral") -> ScenarioCost:
    """场景基线 × signal 乘数（不含上下文/学习校准，供简单调用与测试）。"""
    base = SCENARIO_COSTS.get(scenario, SCENARIO_COSTS[SC_DEFAULT])
    fp_mult, fn_mult = SIGNAL_COST_MULT.get(signal, SIGNAL_COST_MULT["neutral"])
    return ScenarioCost(fp=base.fp * fp_mult, fn=base.fn * fn_mult)


@dataclass(frozen=True)
class CostContext:
    """上下文因子：由调用方从真实运行时状态填充，不是拍脑袋常数。"""
    group_activity: float = 0.0   # 近5分钟群内消息密度 0~1
    recent_speak: float = 0.0     # 近10分钟本 bot 发言数归一化 0~1
    off_hours: float = 0.0        # 是否非工作时段 0/1
    affection: float = 0.0        # 对发言人的亲近度 0~1
    directness: float = 0.0       # direct=1, about=0.3
    unanswered: float = 0.0       # 该发言人是否有被忽略历史 0~1


def cost_with_context(scenario: str, signal: str = "neutral",
                      ctx: CostContext | None = None) -> ScenarioCost:
    """上下文成本函数：C_FP(ctx) / C_FN(ctx)。

    C_FP = base × signal_FP × (1 + Σ w·因子)
    C_FN = base × signal_FN × (1 + Σ w·因子)
    """
    base = cost_for(scenario, signal)
    c = ctx or CostContext()
    fp_factor = 1.0 + sum(
        weight * float(getattr(c, name, 0.0) or 0.0)
        for name, weight in CTX_FP_WEIGHTS.items())
    fn_factor = 1.0 + sum(
        weight * float(getattr(c, name, 0.0) or 0.0)
        for name, weight in CTX_FN_WEIGHTS.items())
    return ScenarioCost(fp=max(0.05, base.fp * fp_factor),
                        fn=max(0.05, base.fn * fn_factor))


def risk_threshold(scenario: str, signal: str = "neutral") -> float:
    """PRISM 发言阈值 q* = C_FP/(C_FP+C_FN)；低于此值静默的期望代价更小。"""
    return cost_for(scenario, signal).threshold


def _hard_gate(trigger: dict[str, Any], ctx: GateContext,
               moment: float, scenario: str = SC_DEFAULT) -> tuple[str, str]:
    """返回 (命中的硬约束名, 原因)；空串表示通过。"""
    salience = float(ctx.salience or trigger.get("salience") or 0)
    floor = SCENE_MIN_SALIENCE.get(scenario, MIN_SALIENCE)
    if salience < floor:
        return "low_salience", f"显著度 {salience:.2f} 低于门槛 {floor:.2f}"

    quiet = (not ctx.work_hours) if ctx.work_hours is not None else in_quiet_hours(moment)
    if quiet:
        return "quiet_hours", f"处于静默时段 {QUIET_START}-{QUIET_END}"

    key = dedup_key(trigger.get("kind", ""), ctx.chat_id,
                    trigger.get("evidence") or {})
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "SELECT created_at FROM speak_decisions WHERE dedup_key=? "
            "AND action=? AND created_at>? ORDER BY id DESC LIMIT 1",
            (key, SPEAK, moment - DEDUP_WINDOW_SEC),
        ).fetchone()
        if row:
            return "dedup", "相同触发原因在去重窗口内已发过言"

        if not ctx.conversational:
            # 实时被谈及的接话不做冷却/日限：真人被喊了不会等 5 分钟再回。
            # 只对定时播报类触发限频，避免刷屏骚扰。
            row = conn.execute(
                "SELECT created_at FROM speak_decisions WHERE chat_id=? AND action=? "
                "AND created_at>? ORDER BY id DESC LIMIT 1",
                (ctx.chat_id, SPEAK, moment - COOLDOWN_SEC),
            ).fetchone()
            if row:
                return "cooldown", f"距上次主动发言不足 {COOLDOWN_SEC}s"

            today = datetime.fromtimestamp(moment).strftime("%Y-%m-%d")
            start_ts = datetime.strptime(today, "%Y-%m-%d").timestamp()
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM speak_decisions WHERE chat_id=? "
                "AND action=? AND created_at>=?",
                (ctx.chat_id, SPEAK, start_ts),
            ).fetchone()
            if int(row["n"]) >= DAILY_CAP:
                return "daily_cap", f"今日主动发言已达上限 {DAILY_CAP}"

    return "", ""


def _write_decision(decision: GateDecision, trigger: dict[str, Any],
                    ctx: GateContext, moment: float) -> int:
    key = dedup_key(trigger.get("kind", ""), ctx.chat_id,
                    trigger.get("evidence") or {})
    signal = str((trigger.get("evidence") or {}).get("signal") or "neutral")
    with _LOCK, _connect() as conn:
        cur = conn.execute(
            "INSERT INTO speak_decisions(chat_id,trigger_kind,dedup_key,action,"
            "reason,hard_gate,llm_action,created_at,scenario,signal,probability,"
            "uncertainty,threshold,cost_fp,cost_fn,deliberated,final_probability) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ctx.chat_id, str(trigger.get("kind") or ""), key, decision.action,
             decision.reason, decision.hard_gate, decision.llm_action, moment,
             decision.scenario, signal, decision.probability, decision.uncertainty,
             decision.threshold, decision.cost_fp, decision.cost_fn,
             int(decision.deliberated), decision.final_probability),
        )
        decision_id = int(cur.lastrowid)
    journal_emit(
        "speak_gate.decision",
        decision_id=decision_id, chat_id=ctx.chat_id,
        trigger_kind=str(trigger.get("kind") or ""), action=decision.action,
        reason=decision.reason, hard_gate=decision.hard_gate,
        llm_action=decision.llm_action, scenario=decision.scenario,
        signal=signal, probability=decision.probability, uncertainty=decision.uncertainty,
        threshold=decision.threshold, cost_fp=decision.cost_fp,
        cost_fn=decision.cost_fn, deliberated=decision.deliberated,
        final_probability=decision.final_probability,
    )
    return decision_id


def build_llm_prompt(trigger: dict[str, Any], ctx: GateContext,
                     state: dict[str, Any] | None,
                     scenario: str = SC_DEFAULT,
                     threshold: float = 0.5,
                     signal: str = "neutral") -> str:
    """把触发事件 + 会话状态 + 情绪状态 + 风险阈值投影成决策 prompt。

    模型输出的是「该说的概率 q」和「不确定性 U」，不是二元标签。
    """
    evidence = trigger.get("evidence") or {}
    session_text = str(evidence.get("session") or "").strip()
    session_block = (
        f"会话状态（我最近说过什么/问过什么，用户这句话是否在回应我）：\n"
        f"{session_text[:600]}\n"
        "若用户这句话是在回答我上一轮的提问，即使没 @ 我、即使很短，也应给高 probability。\n"
        if session_text else ""
    )
    return (
        "你是群机器人的发言决策器。判断这条消息有多值得在无人 @ 时主动开口。\n"
        "只输出 JSON：{\"probability\": 0.0~1.0, \"uncertainty\": 0.0~1.0, "
        "\"reason\": \"一句话理由\", "
        "\"affect\": {\"valence\": -0.3~0.3, \"curiosity\": -0.3~0.3}}\n"
        "probability = 你认为「该主动说一句」的概率；"
        "uncertainty = 你对这个判断有多不确定（信息不足/理由矛盾就调高）。\n"
        "affect 是这件事让你产生的情绪增量（不是当前状态）：只填确有变化的维度，"
        "阈值 -0.3~0.3，没有就给空对象。\n"
        "场景原则：\n"
        "- 别人直接对我说、问我、回应我、评价我、骂我/挑衅 → probability 高"
        "（真人被喊会接话；被骂要有分寸地回，不骂回去不升级冲突）。\n"
        "- 第三人称平静谈论我、不期待我回应 → probability 低。\n"
        "- 与我无关、或纯定时播报没什么可补充 → probability 低。\n"
        f"本轮场景：{scenario}；语义信号：{signal}；风险阈值 q*={threshold:.3f}"
        "（probability 超过它才值得说，低于它静默代价更小）。\n"
        "注意：触发事件里的 reason 只是上游判断参考，你要独立判断，不要照搬结论。\n\n"
        f"{session_block}"
        f"触发事件：{json.dumps(trigger, ensure_ascii=False, default=str)[:800]}\n"
        f"当前情绪：{json.dumps(state or {}, ensure_ascii=False, default=str)[:800]}\n"
        f"显著度：{float(ctx.salience or trigger.get('salience') or 0):.2f}\n"
    )


def build_deliberation_prompt(trigger: dict[str, Any],
                              first_probability: float,
                              threshold: float,
                              first_reason: str) -> str:
    """二次复核 prompt：专查误触发，不是重复问一遍。"""
    return (
        "你是主动发言的复核器。第一次判断在边界上，需要你独立复核："
        "这条消息到底是不是在期待机器人回应？\n"
        "重点检查三类误触发：\n"
        "1) 消息只是提到机器人这个词，但不是对我说话；\n"
        "2) 消息是对别人说的，我只是恰好在群里；\n"
        "3) 上一轮已经回应过同样的事，再说就是重复打扰。\n"
        "只输出 JSON：{\"probability\": 0.0~1.0, \"uncertainty\": 0.0~1.0, "
        "\"reason\": \"复核依据\"}。\n"
        f"第一次判断：probability={first_probability:.3f}，阈值 q*={threshold:.3f}，"
        f"理由：{first_reason[:160]}\n"
        f"触发事件：{json.dumps(trigger, ensure_ascii=False, default=str)[:600]}\n"
        "如果你确认这确实是冲机器人来的、值得回应，给高 probability；"
        "如果有上面的误触发迹象，给低 probability。\n"
    )


def _parse_verdict(text: Any) -> tuple[float, float, str, dict[str, float] | None]:
    """解析 q/U/reason/affect；兼容 markdown code fence、前后多余文字与旧版 {speak:bool}。"""
    obj = extract_json_obj(text)
    if obj is None:
        return 0.0, 1.0, "决策模型输出无法解析，保守沉默", None

    # 旧格式兼容：speak=true → q=0.9, speak=false → q=0.1
    if "probability" in obj:
        try:
            probability = max(0.0, min(1.0, float(obj.get("probability"))))
        except (ValueError, TypeError):
            probability = 0.0
    else:
        probability = 0.9 if obj.get("speak") is True else 0.1

    try:
        uncertainty = max(0.0, min(1.0, float(obj.get("uncertainty") or 0)))
    except (ValueError, TypeError):
        uncertainty = 0.5 if "uncertainty" in obj else 0.0

    reason = str(obj.get("reason") or "").strip()[:200] or "模型未给出理由"
    affect: dict[str, float] = {}
    raw_affect = obj.get("affect")
    if isinstance(raw_affect, dict):
        for key, value in raw_affect.items():
            try:
                number = float(value)
            except (ValueError, TypeError):
                continue
            if key in ("valence", "arousal", "tension", "curiosity", "grudge", "affection"):
                affect[key] = max(-0.3, min(0.3, number))
    return probability, uncertainty, reason, (affect or None)


def _parse_llm(text: Any) -> tuple[str, str, dict[str, float] | None]:
    """兼容旧接口：从模型输出提取 speak/理由/情绪增量。

    保留此函数供旧调用方与测试使用；新决策走 _parse_verdict。
    """
    probability, uncertainty, reason, affect = _parse_verdict(text)
    action = SPEAK if probability >= 0.5 else SUPPRESS
    return action, reason, affect


def _combine_probabilities(q1: float, u1: float, q2: float, u2: float) -> float:
    """复核融合：更确定（U 小）的那次权重大。"""
    w1 = 1.0 / max(0.05, u1)
    w2 = 1.0 / max(0.05, u2)
    return (q1 * w1 + q2 * w2) / (w1 + w2)


def _build_cost_context(trigger: dict[str, Any], scenario: str,
                        state: dict[str, Any] | None,
                        ctx: GateContext, moment: float) -> CostContext:
    """从真实运行状态推导成本因子；任何异常都退化为中性(0)，保证可运行。"""
    try:
        actor = str(trigger.get("actor") or "")
        # 亲近度：affect.snapshot 的 relations[actor].affection ∈ [-1,1] → [0,1]
        affection = 0.0
        if state and actor:
            rel = ((state.get("relations") or {}).get(actor) or {})
            affection = max(0.0, min(1.0, (float(rel.get("affection") or 0) + 1) / 2))

        # 近期发言密度：从 speak_decisions 读近 5/10 分钟 speak 次数
        recent = recent_decisions(50, ctx.chat_id)
        last_5m = [r for r in recent
                   if moment - float(r.get("created_at") or 0) <= 300]
        last_10m = [r for r in recent
                    if moment - float(r.get("created_at") or 0) <= 600]
        group_activity = min(1.0, len(last_5m) / 10.0)
        recent_speak = min(1.0, sum(
            1 for r in last_10m if r.get("action") == SPEAK) / 5.0)

        # 被忽略倾向：本群近期 relevance 触发中 suppress 的比例
        # （speak_decisions 不存 actor，用群级比例作近似信号）
        unanswered = 0.0
        rel_rows = [r for r in recent if r.get("trigger_kind") == "relevance"][:20]
        if rel_rows:
            unanswered = sum(
                1 for r in rel_rows if r.get("action") == SUPPRESS
            ) / len(rel_rows)

        directness = 1.0 if scenario == SC_DIRECT else 0.3
        off_hours = 1.0 if (ctx.work_hours is False or in_quiet_hours(moment)) else 0.0
        return CostContext(
            group_activity=group_activity, recent_speak=recent_speak,
            off_hours=off_hours, affection=affection,
            directness=directness, unanswered=unanswered,
        )
    except Exception:
        return CostContext(directness=1.0 if scenario == SC_DIRECT else 0.3)


async def _call_llm(llm_fn: Callable[[str], Awaitable[str]],
                    prompt: str) -> tuple[float, float, str, dict[str, float] | None]:
    """带超时的模型调用；异常 fail-closed（q=0, U=1）。"""
    import asyncio
    try:
        raw = await asyncio.wait_for(llm_fn(prompt), timeout=LLM_TIMEOUT)
    except Exception as exc:
        return 0.0, 1.0, f"决策模型异常：{type(exc).__name__}", None
    return _parse_verdict(raw)


async def decide(trigger: Any, ctx: GateContext,
                 state: dict[str, Any] | None = None,
                 llm_fn: Callable[[str], Awaitable[str]] | None = None,
                 now: float | None = None) -> GateDecision:
    """风险敏感决策；不执行发言。

    流程：硬约束 → 场景成本 → 模型给 q/U → 边界或高不确定时 deliberation → 风险比较。
    """
    info = dict(trigger) if isinstance(trigger, dict) else {
        "kind": getattr(trigger, "kind", ""),
        "source": getattr(trigger, "source", ""),
        "chat_id": getattr(trigger, "chat_id", ""),
        "actor": getattr(trigger, "actor", ""),
        "salience": getattr(trigger, "salience", 0.5),
        "ts": getattr(trigger, "ts", ""),
        "evidence": dict(getattr(trigger, "evidence", {}) or {}),
    }
    moment = float(now) if now is not None else time.time()
    effective_ctx = GateContext(
        chat_id=str(ctx.chat_id or info.get("chat_id") or ""),
        now=moment, work_hours=ctx.work_hours,
        salience=float(ctx.salience or info.get("salience") or 0),
        conversational=ctx.conversational,
    )
    scenario = classify_scenario(info)
    # signal 由 relevance 层结构化输出；无 signal 时退回 neutral
    evidence = info.get("evidence") or {}
    signal = str(evidence.get("signal") or "neutral").strip().lower()
    if signal not in SIGNAL_COST_MULT:
        signal = "neutral"

    # 从真实状态构造上下文因子（不是拍脑袋常数）
    cost_ctx = _build_cost_context(info, scenario, state, effective_ctx, moment)
    cost = cost_with_context(scenario, signal, cost_ctx)

    # 反馈学习：用历史真实反应校准成本乘数（样本不足时 1.0，不影响冷启动）
    fp_learn, fn_learn = feedback_mod.learned_multipliers(
        scenario, signal,
        min_samples=LEARN_MIN_SAMPLES,
        fp_weight=LEARN_FP_WEIGHT, fn_weight=LEARN_FN_WEIGHT,
    )
    cost = ScenarioCost(fp=cost.fp * fp_learn, fn=cost.fn * fn_learn)
    threshold = cost.threshold

    def finalize(action: str, reason: str, *, hard_gate: str = "",
                 llm_action: str = "", affect: dict[str, float] | None = None,
                 q: float = 0.0, u: float = 0.0, deliberated: bool = False,
                 final_q: float | None = None) -> GateDecision:
        d = GateDecision(
            action, reason, hard_gate=hard_gate, llm_action=llm_action,
            affect=affect, scenario=scenario, probability=q, uncertainty=u,
            threshold=threshold, cost_fp=cost.fp, cost_fn=cost.fn,
            deliberated=deliberated,
            final_probability=final_q if final_q is not None else q,
        )
        return replace(d, id=_write_decision(d, info, effective_ctx, moment))

    gate, reason = _hard_gate(info, effective_ctx, moment, scenario)
    if gate:
        return finalize(SUPPRESS, reason, hard_gate=gate)

    if llm_fn is None:
        return finalize(SUPPRESS, "未配置决策模型，保守沉默", llm_action=SUPPRESS)

    q1, u1, reason1, affect = await _call_llm(
        llm_fn, build_llm_prompt(info, effective_ctx, state, scenario, threshold, signal))

    # 模型完全失败（解析不出概率）→ 保守沉默
    failed = any(marker in reason1 for marker in ("异常", "无法解析", "格式错误"))
    if failed and q1 <= 0.0 and u1 >= 1.0:
        return finalize(SUPPRESS, reason1, llm_action=SUPPRESS, q=q1, u=u1)

    need_deliberation = (
        abs(q1 - threshold) < DELIBERATION_BAND or u1 > HIGH_UNCERTAINTY
    )
    if need_deliberation:
        q2, u2, reason2, _ = await _call_llm(
            llm_fn,
            build_deliberation_prompt(info, q1, threshold, reason1),
        )
        final_q = _combine_probabilities(q1, u1, q2, u2)
        combined_reason = f"{reason1}；复核：{reason2}"
        action = SPEAK if final_q > threshold else SUPPRESS
        return finalize(action, combined_reason, llm_action=action, affect=affect,
                        q=q1, u=u1, deliberated=True, final_q=final_q)

    action = SPEAK if q1 > threshold else SUPPRESS
    return finalize(action, reason1, llm_action=action, affect=affect,
                    q=q1, u=u1)


def recent_decisions(limit: int = 50, chat_id: str = "") -> list[dict[str, Any]]:
    """审计入口：读回最近的决策记录（含风险模型字段）。"""
    size = int(max(1, min(int(limit), 500)))
    where = "WHERE chat_id=?" if chat_id else ""
    params: list[Any] = [chat_id] if chat_id else []
    params.append(size)
    try:
        with _LOCK, _connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM speak_decisions {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
    except sqlite3.Error:
        return []
    return [dict(row) for row in rows]
