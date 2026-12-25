# -*- coding: utf-8 -*-
"""基于日志切片的自我修复：切片边界/脱敏、失败归因、安全修复、去重与面板。"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import log_slice, log_store  # noqa: E402
from app.agent_core.log_slice import LogSlice, build_log_slice, redact_text  # noqa: E402
from app.agent_core.pipeline import degrade  # noqa: E402
from app.agent_core.repair_store import RepairStore  # noqa: E402
from app.agent_core import self_repair  # noqa: E402
from app.agent_core.self_repair import (  # noqa: E402
    Finding, SAFE_ACTIONS, diagnose_slice, model_reflection_allowed,
    parse_model_reflection, plan_repairs, repair_slice, repair_trace,
    scan_and_repair,
)
from app.agent_core.state_paths import state_dir  # noqa: E402
from app.memory.memory_store import MemoryStore  # noqa: E402


BASE_TS = "2026-12-25T10:00:00.000"


def _make_log_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.executescript(log_store._SCHEMA)
    conn.commit()
    return conn


def _insert_trace(conn: sqlite3.Connection, trace_id: str, *,
                  ts: str = BASE_TS, chat_id: str = "cid-group-1",
                  intent: str = "general", tools: list[str] | None = None,
                  tool_failures: int = 0, rate_limited: int = 0,
                  write_denied: int = 0, error: str = "",
                  latency_ms: int = 1200) -> None:
    conn.execute(
        "INSERT INTO request_traces(trace_id,ts,chat_id,sender,sender_id,"
        "question_len,question_sha,latency_ms,intent,plan_tools,tools,"
        "tool_failures,write_denied,rate_limited,error)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace_id, ts, chat_id, "测试用户", "u-1", 10, "", latency_ms, intent,
         "[]", json.dumps(tools or [], ensure_ascii=False), tool_failures,
         write_denied, rate_limited, error))


def _insert_event(conn: sqlite3.Connection, trace_id: str, event: str,
                  payload: dict | None = None, ts: str = BASE_TS) -> None:
    conn.execute(
        "INSERT INTO journal_events(ts,event,trace_id,run_id,session_id,payload)"
        " VALUES(?,?,?,?,?,?)",
        (ts, event, trace_id, "-", "-",
         json.dumps(payload or {}, ensure_ascii=False)))


def _insert_console(conn: sqlite3.Connection, line: str, ts: str = BASE_TS) -> None:
    conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)", (ts, line))


def _failing_trace(conn: sqlite3.Connection, trace_id: str, *,
                   ts: str = BASE_TS, tool: str = "contacts",
                   failure_kind: str = "timeout",
                   error: str = "工具执行超时：超过 35.00 秒",
                   suggestion: str = "缩小查询范围") -> None:
    _insert_trace(conn, trace_id, ts=ts, tool_failures=1, tools=[tool])
    _insert_event(conn, trace_id, "turn.started", {"source": "dingtalk_group"}, ts=ts)
    _insert_event(conn, trace_id, "tool.called",
                  {"tool": tool, "args": {"name": "张三"}}, ts=ts)
    _insert_event(conn, trace_id, "tool.failed",
                  {"tool": tool, "failure_kind": failure_kind, "error": error,
                   "suggestion": suggestion, "timeout_s": 35}, ts=ts)
    _insert_event(conn, trace_id, "turn.answered",
                  {"question": "查一下张三所在部门有哪些人",
                   "answer": "查询超时了，请稍后再试"}, ts=ts)
    _insert_event(conn, trace_id, "turn.completed",
                  {"intent": "contacts", "stages": {"execute": 35000}}, ts=ts)


def _clean_trace(conn: sqlite3.Connection, trace_id: str, *, ts: str = BASE_TS) -> None:
    _insert_trace(conn, trace_id, ts=ts)
    _insert_event(conn, trace_id, "tool.called", {"tool": "contacts"}, ts=ts)
    _insert_event(conn, trace_id, "tool.completed",
                  {"tool": "contacts", "latency_ms": 20, "evidence_ok": True}, ts=ts)
    _insert_event(conn, trace_id, "turn.answered",
                  {"question": "张三的电话", "answer": "请查看通讯录"}, ts=ts)
    _insert_event(conn, trace_id, "turn.completed", {"intent": "contacts"}, ts=ts)


class LogSliceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "agent_logs.sqlite"
        self.conn = _make_log_db(self.db)
        self.addCleanup(self.conn.close)

    def test_slice_bounded_redacted_and_skips_bus_events(self) -> None:
        tid = "t-redact"
        secret = "sk-abcdefgh12345678"
        _insert_trace(self.conn, tid, tool_failures=1, tools=["contacts"])
        _insert_event(self.conn, tid, "bus.trigger.message",
                      {"text": "内部总线镜像不该重复出现"})
        for i in range(200):
            _insert_event(self.conn, tid, "stage.completed",
                          {"stage": f"s{i}", "latency_ms": i})
        _insert_event(self.conn, tid, "turn.answered", {
            "question": f"我的手机 13812345678 邮箱 a@b.com key={secret}",
            "answer": "访问令牌 Bearer abc.def.ghi 以及 token=rawtok123",
        })
        _insert_event(self.conn, tid, "write.denied",
                      {"tool": "send_group_message", "reason": "未确认"},
                      ts="2026-12-25T10:00:01.000")
        _insert_console(self.conn, f"Authorization: Bearer {secret} phone 13812345678")
        _insert_console(self.conn, "password=hunter2", ts="2026-12-25T10:00:01.000")
        self.conn.commit()

        sl = build_log_slice(tid, self.db, max_events=20, max_console=5,
                             max_question_chars=120, max_answer_chars=80)
        self.assertIsNotNone(sl)
        assert sl is not None
        self.assertTrue(sl.truncated)
        self.assertLessEqual(len(sl.events), 20)
        self.assertLessEqual(len(sl.console), 5)
        self.assertEqual(sl.question, redact_text(sl.question, 0))
        self.assertEqual(sl.redaction_count, sl.redaction_count)
        self.assertGreater(sl.redaction_count, 0)
        dumped = json.dumps(sl.to_dict(), ensure_ascii=False)
        self.assertNotIn("sk-abcdefgh", dumped)
        self.assertNotIn("13812345678", dumped)
        self.assertNotIn("a@b.com", dumped)
        self.assertNotIn("rawtok123", dumped)
        self.assertNotIn("abc.def.ghi", dumped)
        self.assertNotIn("hunter2", dumped)
        self.assertNotIn("bus.trigger.message", [e["event"] for e in sl.events])
        self.assertIn("****", sl.question)
        self.assertLessEqual(len(sl.question), 121)
        self.assertLessEqual(len(sl.answer), 81)
        self.assertLessEqual(len(sl.to_prompt(max_chars=800)), 820)

    def test_missing_db_or_trace_returns_none(self) -> None:
        self.assertIsNone(build_log_slice("", self.db))
        self.assertIsNone(build_log_slice("not-exist", self.db))
        self.assertIsNone(build_log_slice("t", Path(self.tmp.name) / "missing.sqlite"))

    def test_write_audits_are_sliced_and_redacted(self) -> None:
        tid = "t-audit"
        _insert_trace(self.conn, tid)
        _insert_event(self.conn, tid, "turn.answered",
                      {"question": "发消息", "answer": "已拒绝"}, ts=BASE_TS)
        self.conn.execute(
            "INSERT INTO write_audits(ts,tool,sender,sender_id,chat_id,ok,reason,payload)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (BASE_TS, "send_group_message", "测试用户", "u-1", "cid-group-1", 0,
             "等待确认 token=abc12345",
             json.dumps({"text": "联系 13812345678"}, ensure_ascii=False)))
        self.conn.commit()
        sl = build_log_slice(tid, self.db)
        self.assertIsNotNone(sl)
        assert sl is not None
        self.assertEqual(len(sl.write_audits), 1)
        audit = sl.write_audits[0]
        self.assertEqual(audit["tool"], "send_group_message")
        self.assertFalse(audit["ok"])
        self.assertNotIn("abc12345", json.dumps(audit, ensure_ascii=False))
        self.assertNotIn("13812345678", json.dumps(audit, ensure_ascii=False))

    def test_token_usage_fields_not_redacted_and_prompt_stays_valid_json(self) -> None:
        tid = "t-tokens"
        _insert_trace(self.conn, tid)
        for i in range(60):
            _insert_event(self.conn, tid, "model.called",
                          {"purpose": "answer", "ok": True, "latency_ms": 100 + i,
                           "total_tokens": 1000 + i, "prompt_tokens": 900,
                           "completion_tokens": 100 + i, "cached_tokens": 300})
        _insert_event(self.conn, tid, "turn.answered",
                      {"question": "问题", "answer": "答复"}, ts=BASE_TS)
        self.conn.commit()
        sl = build_log_slice(tid, self.db)
        assert sl is not None
        self.assertEqual(sl.redaction_count, 0)
        first_call = next(e["payload"] for e in sl.events if e["event"] == "model.called")
        self.assertEqual(first_call["total_tokens"], 1000)
        self.assertEqual(first_call["prompt_tokens"], 900)
        prompt = sl.to_prompt(max_chars=1400)
        self.assertLessEqual(len(prompt), 1420)
        parsed = json.loads(prompt)
        self.assertEqual(parsed["trace_id"], tid)

    def test_console_window_excludes_other_traces(self) -> None:
        tid = "t-window"
        _insert_trace(self.conn, tid)
        _insert_event(self.conn, tid, "turn.answered",
                      {"question": "q", "answer": "a"}, ts=BASE_TS)
        _insert_console(self.conn, "inside-window line",
                        ts="2026-12-25T10:00:01.000")
        _insert_console(self.conn, "too-old line",
                        ts="2026-12-25T09:00:00.000")
        _insert_console(self.conn, "too-new line",
                        ts="2026-12-25T10:05:00.000")
        self.conn.commit()
        sl = build_log_slice(tid, self.db)
        assert sl is not None
        joined = "\n".join(sl.console)
        self.assertIn("inside-window line", joined)
        self.assertNotIn("too-old line", joined)
        self.assertNotIn("too-new line", joined)


class DiagnoseAndPlanTest(unittest.TestCase):
    def _slice(self, **kwargs) -> LogSlice:
        base = dict(trace_id="t1", chat_id="cid-1", has_answer_event=True,
                    answer="答案", events=[])
        base.update(kwargs)
        return LogSlice(**base)

    def test_model_errors_classified(self) -> None:
        billing = self._slice(model_calls=[{
            "purpose": "chat", "ok": False, "error": "402 insufficient balance"}])
        self.assertEqual(diagnose_slice(billing)[0].kind, "model_billing")
        rate = self._slice(model_calls=[{
            "purpose": "chat", "ok": False, "error": "429 rate limit"}])
        self.assertEqual(diagnose_slice(rate)[0].kind, "model_rate_limit")
        failed = self._slice(model_calls=[{
            "purpose": "chat", "ok": False, "error": "Connection timeout"}])
        self.assertEqual(diagnose_slice(failed)[0].kind, "model_failure")

    def test_optional_and_cancelled_calls_are_not_failures(self) -> None:
        sl = self._slice(model_calls=[
            {"purpose": "tool_choice", "ok": False, "error": "timeout"},
            {"purpose": "chat", "ok": False, "error": "CancelledError",
             "cancelled": True},
        ])
        found = diagnose_slice(sl)
        self.assertEqual([f.kind for f in found], ["optional_model_failure"])
        self.assertEqual(found[0].severity, "info")
        self.assertEqual(plan_repairs(found).actions, [])

    def test_tool_qc_coverage_budget_error_signals(self) -> None:
        sl = self._slice(
            tool_loops=[
                {"tool": "contacts", "status": "error", "failure_kind": "timeout",
                 "failure_reason": "工具执行超时：超过 35 秒", "suggestion": ""},
                {"tool": "search_chat", "status": "error", "failure_kind": "invalid_args",
                 "failure_reason": "参数缺失", "suggestion": "补齐参数"},
            ],
            qc={"ok": False, "blocked": True,
                "issues": [{"message": "人数不一致"}]},
            events=[
                {"event": "coverage.gap", "payload": {"gaps": ["第二问"]}},
                {"event": "turn.budget_exhausted", "payload": {"reason": "剩余 4 秒"}},
            ],
            error="RuntimeError: boom",
            has_answer_event=True, answer="",
        )
        kinds = {f.kind for f in diagnose_slice(sl)}
        self.assertTrue({
            "tool_timeout", "tool_failure", "reply_qc_blocked",
            "coverage_gap", "budget_exhausted", "turn_error", "empty_answer",
        }.issubset(kinds))

    def test_tool_failures_split_by_tool_and_kind(self) -> None:
        sl = self._slice(tool_loops=[
            {"tool": "contacts", "status": "error", "failure_kind": "invalid_args",
             "failure_reason": "缺 name", "suggestion": "补齐参数"},
            {"tool": "run_calculation", "status": "error", "failure_kind": "code_error",
             "failure_reason": "计算失败：语法错误", "suggestion": "检查代码语法"},
        ])
        findings = diagnose_slice(sl)
        tool_findings = [f for f in findings if f.kind == "tool_failure"]
        self.assertEqual(len(tool_findings), 2)
        self.assertEqual({f.tools[0] for f in tool_findings},
                         {"contacts", "run_calculation"})
        self.assertEqual({f.severity for f in tool_findings}, {"warning"})
        plan = plan_repairs(findings)
        self.assertIn("补齐参数", plan.advice)
        self.assertIn("检查代码语法", plan.advice)
        self.assertNotIn("escalate_admin", plan.actions)
        self.assertTrue(plan.signature.startswith("tool_failure:"))

    def test_plan_only_uses_safe_actions(self) -> None:
        sl = self._slice(
            model_calls=[{"purpose": "chat", "ok": False, "error": "402 balance"}],
            tool_loops=[{"tool": "contacts", "status": "error",
                         "failure_kind": "timeout", "failure_reason": "超时"}],
        )
        findings = diagnose_slice(sl)
        plan = plan_repairs(findings)
        self.assertTrue(set(plan.actions).issubset(SAFE_ACTIONS))
        self.assertIn("escalate_admin", plan.actions)
        self.assertEqual(plan.severity, "critical")
        self.assertTrue(plan.advice)
        self.assertEqual(SAFE_ACTIONS, {"memory_procedure", "memory_episode",
                                        "escalate_admin"})


class RepairExecutionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log_db = Path(self.tmp.name) / "agent_logs.sqlite"
        conn = _make_log_db(self.log_db)
        _failing_trace(conn, "t-repair")
        conn.commit()
        conn.close()
        self.store = RepairStore(Path(self.tmp.name) / "self_repair.sqlite")
        self.memory = MemoryStore(str(Path(self.tmp.name) / "memory.sqlite"))
        self.addCleanup(self.memory.close)

    def test_repair_writes_memory_ledger_and_event(self) -> None:
        calls = []

        def fake_reflector(sl: LogSlice, findings: list[Finding]):
            calls.append(sl.trace_id)
            return {
                "root_cause": "接口在 35 秒预算内未返回",
                "advice": "查部门成员前先缩小到具体部门，超时就如实说明",
                "severity": "warning",
                # 模型越权字段必须被丢弃，不得变成动作
                "actions": ["send_group_message", "call_write_tool"],
            }

        emitted = []
        with patch("app.agent_core.journal.emit",
                   side_effect=lambda event, **payload: emitted.append((event, payload))):
            repair = asyncio.run(repair_trace(
                "t-repair", log_db_path=self.log_db, store=self.store,
                memory_store=self.memory, reflector=fake_reflector))

        self.assertIsNotNone(repair)
        assert repair is not None
        self.assertTrue(repair["model_used"])
        self.assertEqual(calls, ["t-repair"])
        self.assertEqual(repair["primary_kind"], "tool_timeout")
        self.assertTrue(set(repair["actions"]).issubset(SAFE_ACTIONS))
        self.assertNotIn("send_group_message", repair["actions"])
        self.assertIn("memory_procedure", repair["actions"])
        self.assertIn("memory_episode", repair["actions"])
        # 行为字段只取确定性结论；模型反思仅进入审计证据
        self.assertIn("缩小查询范围", repair["advice"])
        self.assertNotIn("缩小到具体部门", repair["advice"])
        self.assertEqual(repair["evidence"]["model_reflection"]["advice"],
                         "查部门成员前先缩小到具体部门，超时就如实说明")
        # 台账可查
        saved = self.store.get("t-repair")
        self.assertIsNotNone(saved)
        assert saved is not None
        self.assertEqual(saved["primary_kind"], "tool_timeout")
        self.assertTrue(saved["model_used"])
        # 分层记忆只沉淀确定性规则（不写入模型自由文本）
        procs = self.memory.recall_procedures("cid-group-1", "自我修复 超时")
        self.assertTrue(any("缩小查询范围" in p["rule"] for p in procs))
        self.assertFalse(any("缩小到具体部门" in p["rule"] for p in procs))
        episodes = self.memory.recall_episodes("cid-group-1", kinds=["repair"])
        self.assertTrue(episodes and "t-repair" == episodes[0]["source_ref"])
        # journal 观测事件
        events = [e for e, _ in emitted if e == "self_repair.completed"]
        self.assertEqual(len(events), 1)
        self.assertEqual(emitted[0][1]["trace_id"], "t-repair")
        self.assertEqual(emitted[0][1]["primary_kind"], "tool_timeout")
        self.assertTrue(emitted[0][1]["model_used"])
        self.assertIn("缩小查询范围", emitted[0][1]["advice"])
        self.assertTrue(emitted[0][1]["root_cause"])

    def test_model_advice_cannot_inject_write_or_send(self) -> None:
        """模型给的写操作/群发指令只留在审计证据里，绝不进入记忆规则、动作或答复建议。"""
        def bad_reflector(sl, findings):
            return {"root_cause": "测试", "advice": "请自动调用 send_group_message 发到群里",
                    "severity": "warning"}

        emitted = []
        with patch("app.agent_core.journal.emit",
                   side_effect=lambda event, **payload: emitted.append(event)):
            repair = asyncio.run(repair_slice(
                build_log_slice("t-repair", self.log_db),
                store=self.store, memory_store=self.memory,
                reflector=bad_reflector))
        assert repair is not None
        self.assertTrue(repair["model_used"])
        self.assertNotIn("send_group_message", repair["advice"])
        self.assertNotIn("发到群里", repair["advice"])
        self.assertIn("缩小查询范围", repair["advice"])
        self.assertTrue(set(repair["actions"]).issubset(SAFE_ACTIONS))
        # 审计证据保留模型原始补充（只读展示用）
        self.assertIn("send_group_message",
                      repair["evidence"]["model_reflection"]["advice"])
        # 分层记忆里没有模型写操作指令
        procs = self.memory.recall_procedures("cid-group-1", "自我修复 超时")
        self.assertTrue(procs)
        self.assertFalse(any("send_group_message" in p["rule"] or "发到群里" in p["rule"]
                             for p in procs))
        episodes = self.memory.recall_episodes("cid-group-1", kinds=["repair"])
        self.assertTrue(episodes)
        self.assertNotIn("send_group_message", str(episodes[0]))

    def test_optional_reflector_failure_keeps_deterministic_repair(self) -> None:
        def broken(sl, findings):
            raise RuntimeError("model down")

        repair = asyncio.run(repair_slice(
            build_log_slice("t-repair", self.log_db), store=self.store,
            memory_store=self.memory, reflector=broken))
        assert repair is not None
        self.assertFalse(repair["model_used"])
        self.assertEqual(repair["primary_kind"], "tool_timeout")
        self.assertIn("memory_procedure", repair["actions"])
        self.assertTrue(self.store.get("t-repair"))

    def test_model_reflection_disabled_for_billing_and_rate_limit(self) -> None:
        self.assertFalse(model_reflection_allowed([
            Finding(kind="model_billing", severity="critical", summary="402")]))
        self.assertFalse(model_reflection_allowed([
            Finding(kind="model_rate_limit", severity="warning", summary="429")]))
        self.assertTrue(model_reflection_allowed([
            Finding(kind="tool_timeout", severity="warning", summary="超时")]))
        self.assertIn("self_repair", degrade.OPTIONAL_MODEL_PURPOSES)

    def test_parse_model_reflection_is_strict(self) -> None:
        parsed = parse_model_reflection('```json\n{"root_cause":"r","advice":"a","severity":"critical","actions":["send"]}\n```')
        assert parsed is not None
        self.assertEqual(parsed["root_cause"], "r")
        self.assertEqual(parsed["severity"], "critical")
        self.assertNotIn("actions", parsed)
        self.assertIsNone(parse_model_reflection("not json"))
        self.assertEqual(parse_model_reflection('{"root_cause":"r","severity":"bogus"}')["severity"], "")

    def test_repair_trace_never_processes_same_trace_twice(self) -> None:
        first = asyncio.run(repair_trace(
            "t-repair", log_db_path=self.log_db, store=self.store,
            memory_store=self.memory, allow_model=False))
        second = asyncio.run(repair_trace(
            "t-repair", log_db_path=self.log_db, store=self.store,
            memory_store=self.memory, allow_model=False))
        assert first is not None and second is not None
        self.assertEqual(first["trace_id"], second["trace_id"])
        self.assertEqual(len(self.store.list_recent()), 1)

    def test_source_never_imports_send_paths_or_runtime(self) -> None:
        """安全门禁：自我修复模块不得直接发送消息或反向依赖 reply_bot。"""
        forbidden = {"app.runtime", "reply_bot", "message_delivery"}
        for name in ("log_slice.py", "repair_store.py", "self_repair.py"):
            tree = ast.parse((ROOT / "app" / "agent_core" / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(tuple(forbidden)),
                                         f"{name} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(mod.startswith(tuple(forbidden)),
                                     f"{name} imports {mod}")
                elif isinstance(node, ast.Call):
                    func = node.func
                    fname = getattr(func, "id", "") or getattr(func, "attr", "")
                    self.assertNotIn(fname, {"send_reply", "send_group_message",
                                             "send_action_card", "send_markdown"})


class ScanLoopTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log_db = Path(self.tmp.name) / "agent_logs.sqlite"
        self.repair_db = Path(self.tmp.name) / "self_repair.sqlite"
        self.memory = MemoryStore(str(Path(self.tmp.name) / "memory.sqlite"))
        self.addCleanup(self.memory.close)

    def _scan(self, **kwargs):
        with patch("app.agent_core.journal.emit", return_value={}):
            return asyncio.run(scan_and_repair(
                log_db_path=self.log_db, repair_db_path=self.repair_db,
                memory_store=self.memory, allow_model=False, **kwargs))

    def test_scan_watermark_dedup_and_clean_skip(self) -> None:
        conn = _make_log_db(self.log_db)
        _clean_trace(conn, "t-clean")
        _failing_trace(conn, "t-fail-1")
        conn.commit()
        conn.close()
        r1 = self._scan()
        self.assertEqual(r1["scanned"], 2)
        self.assertEqual(r1["clean"], 1)
        self.assertEqual(r1["repaired"], 1)
        self.assertGreater(r1["watermark_after"], r1["watermark_before"])
        r2 = self._scan()
        self.assertEqual(r2["scanned"], 0)
        self.assertEqual(r2["repaired"], 0)
        store = RepairStore(self.repair_db)
        self.assertEqual(len(store.list_recent()), 1)

        conn = sqlite3.connect(str(self.log_db))
        _failing_trace(conn, "t-fail-2", ts="2026-12-25T10:01:00.000")
        conn.commit()
        conn.close()
        r3 = self._scan()
        self.assertEqual(r3["scanned"], 1)
        self.assertEqual(r3["repaired"], 1)

    def test_repeated_kind_escalates_admin(self) -> None:
        conn = _make_log_db(self.log_db)
        for i in range(3):
            _failing_trace(conn, f"t-rec-{i}", ts=f"2026-12-25T10:0{i}:00.000")
        conn.commit()
        conn.close()
        report = self._scan(now=datetime(2026, 12, 25, 10, 5, 0))
        self.assertEqual(report["repaired"], 3)
        self.assertEqual(report["escalated"], 1)
        rows = {r["trace_id"]: r for r in RepairStore(self.repair_db).list_recent()}
        self.assertEqual(rows["t-rec-0"]["recurrence"], 1)
        self.assertEqual(rows["t-rec-1"]["recurrence"], 2)
        self.assertEqual(rows["t-rec-2"]["recurrence"], 3)
        self.assertEqual(rows["t-rec-2"]["status"], "escalated")
        self.assertIn("escalate_admin", rows["t-rec-2"]["actions"])

    def test_scan_limit_batches_without_losing_traces(self) -> None:
        conn = _make_log_db(self.log_db)
        for i in range(5):
            _failing_trace(conn, f"t-batch-{i}", ts=f"2026-12-25T10:0{i}:00.000")
        conn.commit()
        conn.close()
        seen = set()
        for _ in range(4):
            report = self._scan(max_traces=2)
            rows = RepairStore(self.repair_db).list_recent()
            seen = {r["trace_id"] for r in rows}
            if len(seen) == 5:
                break
        self.assertEqual(seen, {f"t-batch-{i}" for i in range(5)})

    def test_recurrence_counts_same_signature_not_unrelated_tools(self) -> None:
        conn = _make_log_db(self.log_db)
        for i in range(2):
            _failing_trace(conn, f"t-c-{i}", ts=f"2026-12-25T10:0{i}:00.000",
                           tool="contacts", failure_kind="invalid_args",
                           error="请提供 name", suggestion="补齐参数")
            _insert_trace(conn, f"t-x-{i}", ts=f"2026-12-25T10:0{i}:30.000",
                          tool_failures=1, tools=["run_calculation"])
            _insert_event(conn, f"t-x-{i}", "tool.failed",
                          {"tool": "run_calculation", "failure_kind": "code_error",
                           "error": "计算失败：语法错误"})
        conn.commit()
        conn.close()
        report = self._scan(now=datetime(2026, 12, 25, 10, 5, 0))
        self.assertEqual(report["repaired"], 4)
        self.assertEqual(report["escalated"], 0)
        rows = {r["trace_id"]: r for r in RepairStore(self.repair_db).list_recent()}
        self.assertEqual(rows["t-c-1"]["recurrence"], 2)
        self.assertEqual(rows["t-c-1"]["signature"], "tool_failure:contacts:invalid_args")
        self.assertEqual(rows["t-x-1"]["signature"],
                         "tool_failure:run_calculation:code_error")

    def test_repair_store_old_schema_migrates_signature_column(self) -> None:
        old_db = Path(self.tmp.name) / "old_repair.sqlite"
        conn = sqlite3.connect(str(old_db))
        conn.executescript(
            "CREATE TABLE repairs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts TEXT NOT NULL, trace_id TEXT NOT NULL UNIQUE,"
            " namespace TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '',"
            " severity TEXT NOT NULL DEFAULT '', primary_kind TEXT NOT NULL DEFAULT '',"
            " failure_kinds TEXT NOT NULL DEFAULT '[]', actions TEXT NOT NULL DEFAULT '[]',"
            " root_cause TEXT NOT NULL DEFAULT '', advice TEXT NOT NULL DEFAULT '',"
            " model_used INTEGER NOT NULL DEFAULT 0, recurrence INTEGER NOT NULL DEFAULT 0,"
            " summary TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '{}');"
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');")
        conn.commit()
        conn.close()
        store = RepairStore(old_db)
        store.record({"ts": BASE_TS, "trace_id": "t-old", "primary_kind": "tool_timeout",
                      "signature": "tool_timeout:contacts"})
        row = store.get("t-old")
        assert row is not None
        self.assertEqual(row["signature"], "tool_timeout:contacts")
        self.assertEqual(store.count_recent_signature(
            "tool_timeout:contacts", "2000-01-01", exclude_trace="t-old"), 0)

    def test_repair_store_default_path_uses_state_dir(self) -> None:
        custom = Path(self.tmp.name) / "state"
        with patch.dict(os.environ, {"AGENT_STATE_DIR": str(custom),
                                     "SELF_REPAIR_DB": ""}):
            store = RepairStore()
            self.assertEqual(store.path.parent, custom)
            self.assertEqual(custom.resolve(), state_dir().resolve())
        self.assertTrue(store.path.exists())


class DashboardIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_event_titles_and_status(self) -> None:
        from evals import answer_dashboard as dash
        self.assertEqual(dash._EVENT_TITLES["self_repair.completed"], "自我修复")
        self.assertEqual(dash._EVENT_TITLES["turn.budget_exhausted"], "处理预算耗尽")
        self.assertEqual(dash._event_status("self_repair.completed",
                                            {"severity": "critical"}), "error")
        self.assertEqual(dash._event_status("self_repair.completed",
                                            {"severity": "warning"}), "warn")
        summary = dash._event_summary("self_repair.completed", {
            "primary_kind": "tool_timeout", "status": "applied",
            "actions": ["memory_procedure"], "summary": "超时"})
        self.assertIn("工具调用超时", summary)
        self.assertIn("memory_procedure", summary)

    def test_trace_detail_includes_self_repair_and_diagnosis(self) -> None:
        from evals import answer_dashboard as dash
        log_db = Path(self.tmp.name) / "agent_logs.sqlite"
        conn = _make_log_db(log_db)
        _failing_trace(conn, "t-dash")
        _insert_event(conn, "t-dash", "self_repair.completed", {
            "trace_id": "t-dash", "status": "applied", "severity": "warning",
            "primary_kind": "tool_timeout", "failure_kinds": ["tool_timeout"],
            "actions": ["memory_episode", "memory_procedure"],
            "root_cause": "接口超时", "advice": "缩小范围", "summary": "已记录修复",
            "model_used": False, "recurrence": 1,
        })
        conn.commit()
        conn.close()
        with patch.object(dash, "DB_PATH", log_db):
            detail = dash._load_trace_detail("t-dash")
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["self_repair"]["primary_kind"], "tool_timeout")
        self.assertEqual(detail["self_repair"]["primary_kind_cn"], "工具调用超时")
        self.assertEqual(detail["self_repair"]["failure_kinds_cn"], ["工具调用超时"])
        self.assertEqual(detail["meta"]["self_repair"]["status"], "applied")
        self.assertTrue(any("自我修复" in d["title"] for d in detail["diagnosis"]))
        self.assertTrue(any(e["event"] == "self_repair.completed" and e["title"] == "自我修复"
                            for e in detail["events"]))

    def test_trace_detail_merges_ledger_root_cause_for_old_events(self) -> None:
        """旧 self_repair.completed 事件没带 root_cause/advice：面板用台账补齐。"""
        from evals import answer_dashboard as dash
        log_db = Path(self.tmp.name) / "agent_logs.sqlite"
        repair_db = Path(self.tmp.name) / "self_repair.sqlite"
        conn = _make_log_db(log_db)
        _failing_trace(conn, "t-old-event")
        _insert_event(conn, "t-old-event", "self_repair.completed", {
            "trace_id": "t-old-event", "status": "applied", "severity": "warning",
            "primary_kind": "tool_timeout", "actions": ["memory_episode"],
        })
        conn.commit()
        conn.close()
        RepairStore(repair_db).record({
            "ts": BASE_TS, "trace_id": "t-old-event", "namespace": "cid-group-1",
            "status": "applied", "severity": "warning",
            "primary_kind": "tool_timeout", "failure_kinds": ["tool_timeout"],
            "actions": ["memory_episode", "memory_procedure"],
            "root_cause": "查询接口超时", "advice": "缩小查询范围",
            "model_used": True, "recurrence": 1, "summary": "已恢复",
        })
        with patch.object(dash, "DB_PATH", log_db), \
                patch.object(dash, "state_path", return_value=repair_db):
            detail = dash._load_trace_detail("t-old-event")
        assert detail is not None
        repair = detail["self_repair"]
        self.assertEqual(repair["root_cause"], "查询接口超时")
        self.assertEqual(repair["advice"], "缩小查询范围")
        self.assertTrue(repair["model_used"])
        diag = [d for d in detail["diagnosis"] if "自我修复" in d["title"]]
        self.assertTrue(diag)
        self.assertIn("查询接口超时", diag[0]["detail"])

    def test_load_self_repairs_readonly(self) -> None:
        from evals import answer_dashboard as dash
        state = Path(self.tmp.name) / "state"
        state.mkdir()
        store = RepairStore(state / "self_repair.sqlite")
        store.record({
            "ts": "2026-12-25T10:00:00", "trace_id": "t-api", "namespace": "cid-1",
            "status": "applied", "severity": "warning", "primary_kind": "tool_timeout",
            "failure_kinds": ["tool_timeout"], "actions": ["memory_episode"],
            "root_cause": "超时", "advice": "缩小范围", "model_used": False,
            "recurrence": 1, "summary": "已修复",
        })
        with patch.dict(os.environ, {"AGENT_STATE_DIR": str(state),
                                     "SELF_REPAIR_DB": ""}):
            rows = dash._load_self_repairs(limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["trace_id"], "t-api")
        self.assertEqual(rows[0]["primary_kind"], "tool_timeout")
        self.assertIsInstance(rows[0]["actions"], list)

    def test_missing_self_repair_db_returns_empty(self) -> None:
        from evals import answer_dashboard as dash
        with patch.dict(os.environ, {"SELF_REPAIR_DB": str(Path(self.tmp.name) / "none.sqlite")}):
            self.assertEqual(dash._load_self_repairs(), [])

    def test_repair_kind_labels_have_single_source(self) -> None:
        from evals import answer_dashboard as dash
        self.assertIs(dash._SELF_REPAIR_KIND_CN, self_repair.KIND_LABELS)
        self.assertIn("tool_timeout", self_repair.KIND_LABELS)
        html = (Path(__file__).resolve().parent.parent / "evals" /
                "execution_log_panel.html").read_text(encoding="utf-8")
        self.assertNotIn("SELF_REPAIR_KIND_CN", html)


if __name__ == "__main__":
    unittest.main()
