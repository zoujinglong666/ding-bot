# -*- coding: utf-8 -*-
"""主动决策健康度报告：让「跑真实流量」这件事可观测。

回答四个问题：
  1. 决策系统有没有在正常工作（决策量 / speak 率 / 硬约束拦截 / 解析失败率）
  2. 主动发言有没有真的发出去（投递成功率、lookup vs 社交接话）
  3. 反馈闭环有没有攒到样本（每个 (场景, signal) 桶的有效样本数、距门槛还差多少）
  4. 学习有没有真的生效（当前 FP/FN 乘数是否仍为 1.0）

只读，不写任何数据；所有表/列缺失都优雅降级，绝不抛异常。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

LEARN_WINDOW_DAYS = 14


def _speak_db() -> Path:
    """动态读环境变量，与 speak_gate/feedback 的 _db_path() 约定一致（便于测试隔离）。"""
    return Path(os.getenv("SPEAK_GATE_DB") or (ROOT / "speak_gate.sqlite"))


def _feedback_db() -> Path:
    return Path(os.getenv("FEEDBACK_DB") or (ROOT / "feedback.sqlite"))


def _log_db() -> Path:
    return Path(os.getenv("AGENT_LOG_DB") or (ROOT / "agent_logs.sqlite"))


def _connect(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _count(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    try:
        row = conn.execute(sql, params).fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error:
        return []


def collect_decisions(hours: float = 24) -> dict[str, Any]:
    """决策概况：量、动作分布、硬约束拦截、解析失败、场景/signal 分布。"""
    conn = _connect(_speak_db())
    if conn is None:
        return {"available": False}
    try:
        since = time.time() - hours * 3600
        cols = _columns(conn, "speak_decisions")
        total = _count(conn, "SELECT COUNT(*) FROM speak_decisions WHERE created_at>=?", (since,))
        actions = {r["action"]: r["n"] for r in _rows(
            conn, "SELECT action, COUNT(*) n FROM speak_decisions "
                  "WHERE created_at>=? GROUP BY action", (since,))}
        gates = {r["hard_gate"]: r["n"] for r in _rows(
            conn, "SELECT hard_gate, COUNT(*) n FROM speak_decisions "
                  "WHERE created_at>=? AND hard_gate!='' GROUP BY hard_gate "
                  "ORDER BY n DESC", (since,))}
        # 解析失败/模型异常：reason 里带这些字样说明 LLM 没给出有效判断
        bad = _count(
            conn, "SELECT COUNT(*) FROM speak_decisions WHERE created_at>=? AND ("
                  "reason LIKE '%无法解析%' OR reason LIKE '%格式错误%' "
                  "OR reason LIKE '%异常%' OR reason LIKE '%不可用%')", (since,))
        buckets = _rows(
            conn, "SELECT scenario, signal, action, COUNT(*) n FROM speak_decisions "
                  "WHERE created_at>=? GROUP BY scenario, signal, action "
                  "ORDER BY n DESC", (since,))
        deliberated = 0
        if "deliberated" in cols:
            deliberated = _count(
                conn, "SELECT COUNT(*) FROM speak_decisions "
                      "WHERE created_at>=? AND deliberated=1", (since,))
        speak = int(actions.get("speak", 0))
        return {
            "available": True,
            "total": total,
            "actions": actions,
            "speak_rate": (speak / total) if total else 0.0,
            "hard_gates": gates,
            "llm_bad": bad,
            "llm_bad_rate": (bad / total) if total else 0.0,
            "buckets": buckets,
            "deliberated": deliberated,
        }
    finally:
        conn.close()


def collect_feedback() -> dict[str, Any]:
    """反馈闭环：每桶有效样本数、距学习门槛差多少、当前乘数是否生效。"""
    from . import feedback as fb
    from . import speak_gate as sg

    conn = _connect(_feedback_db())
    if conn is None:
        return {"available": False}
    try:
        since = time.time() - LEARN_WINDOW_DAYS * 86400
        kinds = {r["feedback"]: r["n"] for r in _rows(
            conn, "SELECT feedback, COUNT(*) n FROM proactive_feedback "
                  "WHERE created_at>=? GROUP BY feedback", (since,))}
        bucket_rows = _rows(
            conn, "SELECT scenario, signal, feedback, action, COUNT(*) n "
                  "FROM proactive_feedback WHERE created_at>=? "
                  "GROUP BY scenario, signal, feedback, action", (since,))
        # 聚合到 (scenario, signal) 桶
        buckets: dict[tuple[str, str], dict[str, int]] = {}
        for r in bucket_rows:
            key = (r["scenario"], r["signal"])
            b = buckets.setdefault(key, {"tp": 0, "fp": 0, "fn": 0, "ignored": 0})
            fb_kind, action = r["feedback"], r["action"]
            if fb_kind == fb.POSITIVE and action == "speak":
                b["tp"] += r["n"]
            elif fb_kind == fb.NEGATIVE and action == "speak":
                b["fp"] += r["n"]
            elif fb_kind == fb.MISSED and action == "suppress":
                b["fn"] += r["n"]
            elif fb_kind == fb.IGNORED:
                b["ignored"] += r["n"]
        details = []
        for (scenario, signal), b in sorted(buckets.items()):
            samples = b["tp"] + b["fp"] + b["fn"]
            fp_mult, fn_mult = fb.learned_multipliers(
                scenario, signal,
                min_samples=sg.LEARN_MIN_SAMPLES,
                fp_weight=sg.LEARN_FP_WEIGHT, fn_weight=sg.LEARN_FN_WEIGHT,
                window_days=LEARN_WINDOW_DAYS)
            details.append({
                "scenario": scenario, "signal": signal, **b,
                "samples": samples,
                "need": max(0, sg.LEARN_MIN_SAMPLES - samples),
                "fp_mult": fp_mult, "fn_mult": fn_mult,
                "learning_active": samples >= sg.LEARN_MIN_SAMPLES,
            })
        total_samples = sum(d["samples"] for d in details)
        return {
            "available": True,
            "kinds": kinds,
            "buckets": details,
            "total_samples": total_samples,
            "min_samples": sg.LEARN_MIN_SAMPLES,
            "any_active": any(d["learning_active"] for d in details),
        }
    finally:
        conn.close()


def collect_delivery(hours: float = 24) -> dict[str, Any]:
    """主动发言投递情况：成功/失败、lookup vs 社交接话。"""
    conn = _connect(_log_db())
    if conn is None:
        return {"available": False}
    try:
        since_iso = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() - hours * 3600))
        sent, failed, modes = 0, 0, {}
        for r in _rows(conn, "SELECT payload FROM journal_events "
                             "WHERE event='proactive.sent' AND ts>=?", (since_iso,)):
            try:
                p = json.loads(r["payload"])
            except (ValueError, TypeError):
                continue
            if p.get("sent"):
                sent += 1
            else:
                failed += 1
            mode = str(p.get("mode") or "chat")
            modes[mode] = modes.get(mode, 0) + 1
        triggers = _count(conn, "SELECT COUNT(*) FROM journal_events "
                                "WHERE event='trigger.relevance' AND ts>=?", (since_iso,))
        return {"available": True, "sent": sent, "failed": failed,
                "modes": modes, "triggers": triggers}
    finally:
        conn.close()


def collect_anomalies(hours: float = 24) -> dict[str, int]:
    """异常信号：模型失败、fail-open、规划解析失败等。"""
    conn = _connect(_log_db())
    if conn is None:
        return {}
    try:
        since_iso = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() - hours * 3600))
        out: dict[str, int] = {}
        for label, pattern in (
            ("决策不可用", "%决策不可用%"),
            ("fail-open", "%fail-open%"),
            ("规划解析失败", "%规划 JSON 解析失败%"),
            ("限流/超时", "%限流%"),
        ):
            out[label] = _count(conn, "SELECT COUNT(*) FROM console_logs "
                                      "WHERE line LIKE ? AND ts>=?", (pattern, since_iso))
        return out
    finally:
        conn.close()


def collect(hours: float = 24) -> dict[str, Any]:
    return {
        "hours": hours,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "decisions": collect_decisions(hours),
        "feedback": collect_feedback(),
        "delivery": collect_delivery(hours),
        "anomalies": collect_anomalies(hours),
    }


def render_markdown(data: dict[str, Any]) -> str:
    """渲染成可读报告（钉钉 markdown 友好）。"""
    hours = data.get("hours", 24)
    lines = [f"### 主动决策健康度（近 {hours:g} 小时）",
             f"生成时间：{data.get('generated_at', '')}", ""]

    d = data.get("decisions") or {}
    if not d.get("available"):
        lines.append("**决策数据**：speak_gate.sqlite 不存在")
    else:
        total = d["total"]
        lines.append("**决策概况**")
        lines.append(f"- 决策 {total} 次，发言 {d['actions'].get('speak', 0)} 次，"
                     f"沉默 {d['actions'].get('suppress', 0)} 次"
                     f"（发言率 {d['speak_rate']*100:.0f}%）")
        if d["hard_gates"]:
            gate_txt = "、".join(f"{k} {v}" for k, v in d["hard_gates"].items())
            lines.append(f"- 硬约束拦截：{gate_txt}")
        if total:
            lines.append(f"- 模型判断失败：{d['llm_bad']} 次"
                         f"（{d['llm_bad_rate']*100:.0f}%）"
                         + ("  ⚠️ 偏高" if d["llm_bad_rate"] > 0.2 else ""))
        if d["deliberated"]:
            lines.append(f"- 触发二次复核：{d['deliberated']} 次")
        if d["buckets"]:
            lines.append("- 场景分布：")
            for b in d["buckets"][:8]:
                lines.append(f"  - {b['scenario']}/{b['signal']} → {b['action']} {b['n']} 次")
    lines.append("")

    f = data.get("feedback") or {}
    if not f.get("available"):
        lines.append("**反馈闭环**：feedback.sqlite 不存在")
    else:
        lines.append("**反馈闭环（14 天窗口）**")
        kinds = f["kinds"]
        lines.append("- 反馈：" + ("、".join(f"{k} {v}" for k, v in kinds.items()) or "暂无"))
        lines.append(f"- 有效学习样本 {f['total_samples']} 条"
                     f"（门槛 {f['min_samples']} 条/桶）")
        if not f["buckets"]:
            lines.append("- 尚无任何桶积累样本")
        for b in f["buckets"]:
            state = "已生效" if b["learning_active"] else f"还差 {b['need']} 条"
            lines.append(
                f"  - {b['scenario']}/{b['signal']}：样本 {b['samples']}"
                f"（tp {b['tp']} / fp {b['fp']} / fn {b['fn']}，ignored {b['ignored']}）"
                f" → {state}，FP×{b['fp_mult']:.2f} FN×{b['fn_mult']:.2f}")
        if not f["any_active"]:
            lines.append("- ⚠️ 学习尚未生效：所有桶样本不足，成本参数仍是初始值")
    lines.append("")

    v = data.get("delivery") or {}
    if v.get("available"):
        lines.append("**投递情况**")
        lines.append(f"- 相关性触发 {v['triggers']} 次 → 发言投递成功 {v['sent']} 次"
                     + (f"、失败 {v['failed']} 次" if v["failed"] else ""))
        if v["modes"]:
            mode_txt = "、".join(f"{k} {n}" for k, n in v["modes"].items())
            lines.append(f"- 模式：{mode_txt}")
        lines.append("")

    a = data.get("anomalies") or {}
    hit = {k: n for k, n in a.items() if n}
    if hit:
        lines.append("**异常信号**")
        for k, n in hit.items():
            lines.append(f"- {k}：{n} 次")
    return "\n".join(lines)


def build_report(hours: float = 24) -> str:
    return render_markdown(collect(hours))
