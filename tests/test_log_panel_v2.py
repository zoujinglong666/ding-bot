# -*- coding: utf-8 -*-
"""执行日志面板 v2：服务端筛选/汇总/详情诊断/对比与前端结构回归。"""
from __future__ import annotations

import asyncio
import json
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


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


class _LogDB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "agent_logs.sqlite"
        conn = sqlite3.connect(self.db)
        conn.executescript("""
            CREATE TABLE request_traces(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trace_id TEXT, ts TEXT, chat_id TEXT, sender TEXT, sender_id TEXT,
                question_len INTEGER, question_sha TEXT, latency_ms INTEGER,
                intent TEXT, plan_tools TEXT, tools TEXT, tool_failures INTEGER,
                write_denied INTEGER, rate_limited INTEGER, error TEXT);
            CREATE TABLE journal_events(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT, event TEXT, trace_id TEXT, run_id TEXT, session_id TEXT,
                payload TEXT);
            CREATE TABLE console_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, line TEXT);
        """)
        now = datetime.now().replace(microsecond=0)
        self.now = now

        def add_trace(tid, minutes_ago, latency, intent, tools, failures, error):
            ts = _iso(now - timedelta(minutes=minutes_ago))
            conn.execute(
                "INSERT INTO request_traces(trace_id,ts,chat_id,sender,sender_id,latency_ms,"
                "intent,plan_tools,tools,tool_failures,write_denied,rate_limited,error) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tid, ts, "c1", "测试用户", "u1", latency, intent, "[]",
                 json.dumps(tools, ensure_ascii=False), failures, 0, 0, error))

        add_trace("t1", 300, 1000, "general", ["contacts"], 0, "")
        add_trace("t2", 120, 6000, "multi_task", ["contacts", "search_chat"], 1, "")
        add_trace("t3", 55, 12000, "general", ["contacts"], 0, "TimeoutError")
        add_trace("t4", 2600, 2000, "general", [], 0, "")
        for tid, q, ans in [
            ("t1", "今天有什么日程", "今天有两个日程"),
            ("t2", "查产品经理并写歌", "产品经理是张三，歌已写好"),
            ("t3", "查组织架构图", "模型服务这次异常"),
            ("t4", "很久以前的问题", "很久以前的回答"),
        ]:
            conn.execute(
                "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
                (_iso(now), "turn.answered", tid,
                 json.dumps({"question": q, "answer": ans}, ensure_ascii=False)))
        evs = [
            ("t1", "model.called", {"purpose": "intent", "model": "m",
                                    "latency_ms": 500, "total_tokens": 100,
                                    "ok": True}),
            ("t1", "model.called", {"purpose": "answer", "model": "m",
                                    "latency_ms": 300, "total_tokens": 200,
                                    "ok": True}),
            ("t2", "model.called", {"purpose": "intent", "model": "m",
                                    "latency_ms": 900, "total_tokens": 300,
                                    "ok": True}),
            ("t2", "model.called", {"purpose": "tool_choice", "model": "m",
                                    "latency_ms": 5000, "total_tokens": 50,
                                    "ok": False, "error_type": "TimeoutError"}),
            ("t2", "stage.completed", {"stage": "intent", "latency_ms": 900,
                                       "action": "continue"}),
            ("t2", "stage.completed", {"stage": "plan", "latency_ms": 5000,
                                       "action": "stop"}),
            ("t3", "model.called", {"purpose": "intent", "model": "m",
                                    "latency_ms": 1000, "total_tokens": 400,
                                    "ok": True}),
            ("t3", "stage.completed", {"stage": "admission", "latency_ms": 200,
                                       "action": "continue"}),
        ]
        for tid, event, payload in evs:
            conn.execute(
                "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
                (_iso(now), event, tid, json.dumps(payload, ensure_ascii=False)))
        # 运行中的 trace（无 request_traces 行）
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            (_iso(now - timedelta(seconds=5)), "turn.started", "trun",
             json.dumps({"source": "dingtalk_group", "question_len": 8},
                        ensure_ascii=False)))
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            (_iso(now - timedelta(seconds=4)), "trigger.message", "trun",
             json.dumps({"actor": "张三"}, ensure_ascii=False)))
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            (_iso(now - timedelta(seconds=3)), "tool.called", "trun",
             json.dumps({"tool": "contacts", "args": {"name": "张三"}},
                        ensure_ascii=False)))
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()


class TestLogPageQuery(_LogDB):
    def test_list_filter_sort_paginate_and_wrapper(self) -> None:
        from evals import answer_dashboard as d

        with patch.object(d, "DB_PATH", self.db):
            page = d._load_log_page(limit=2, offset=0)
            self.assertEqual(page["total"], 5)  # 4 完成 + 1 运行中
            self.assertEqual(len(page["traces"]), 2)
            self.assertTrue(page["has_more"])
            self.assertEqual(page["traces"][0]["trace_id"], "trun")
            self.assertEqual(page["traces"][0]["status"], "running")

            slow = d._load_log_page(status="slow")
            self.assertEqual([t["trace_id"] for t in slow["traces"]], ["trun", "t3", "t2"])
            fail = d._load_log_page(status="tool_fail")
            self.assertEqual([t["trace_id"] for t in fail["traces"]], ["t2"])
            err = d._load_log_page(status="error")
            self.assertIn("t3", [t["trace_id"] for t in err["traces"]])
            self.assertIn("t2", [t["trace_id"] for t in err["traces"]])

            multi = d._load_log_page(intent="multi_task")
            self.assertEqual([t["trace_id"] for t in multi["traces"]], ["t2"])
            by_tool = d._load_log_page(tool="search_chat")
            self.assertEqual([t["trace_id"] for t in by_tool["traces"]], ["t2"])
            q = d._load_log_page(query="写歌")
            self.assertEqual([t["trace_id"] for t in q["traces"]], ["t2"])

            window = d._load_log_page(window="1h")
            ids = [t["trace_id"] for t in window["traces"]]
            self.assertNotIn("t4", ids)
            self.assertIn("t3", ids)

            by_latency = d._load_log_page(sort="latency")
            done = [t["trace_id"] for t in by_latency["traces"] if not t.get("running")]
            self.assertEqual(done[0], "t3")
            by_fail = d._load_log_page(sort="failures")
            done_f = [t["trace_id"] for t in by_fail["traces"] if not t.get("running")]
            self.assertEqual(done_f[0], "t2")

            second = d._load_log_page(limit=2, offset=2)
            self.assertEqual(len(second["traces"]), 2)
            self.assertTrue(second["has_more"])
            last = d._load_log_page(limit=2, offset=4)
            self.assertEqual(len(last["traces"]), 1)
            self.assertFalse(last["has_more"])

            legacy = d._load_log_traces(limit=10)
            self.assertIsInstance(legacy, list)
            self.assertEqual(len(legacy), 5)

    def test_summary_and_facets(self) -> None:
        from evals import answer_dashboard as d

        with patch.object(d, "DB_PATH", self.db):
            page = d._load_log_page(window="24h")
        s = page["summary"]
        self.assertEqual(s["total"], 4)  # t1,t2,t3,trun
        self.assertEqual(s["running"], 1)
        self.assertEqual(s["error"], 1)
        self.assertEqual(s["warn"], 1)
        self.assertEqual(s["slow"], 3)  # t2 + t3 + trun
        self.assertEqual(s["tool_failures"], 1)
        self.assertEqual(s["total_tokens"], 1050)
        self.assertEqual(s["model_calls"], 5)
        self.assertEqual(s["model_failures"], 1)
        self.assertGreaterEqual(s["p95_latency_ms"], 6000)
        self.assertAlmostEqual(s["success_rate"], 0.3333, places=4)
        intents = {x["value"] for x in page["facets"]["intents"]}
        self.assertTrue({"general", "multi_task"} <= intents)
        tools = {x["value"] for x in page["facets"]["tools"]}
        self.assertIn("search_chat", tools)
        # 每条 trace 带 token / 模型调用计数
        t1 = [t for t in page["traces"] if t["trace_id"] == "t1"][0]
        self.assertEqual(t1["tokens"], 300)
        self.assertEqual(t1["model_calls"], 2)
        t2 = [t for t in page["traces"] if t["trace_id"] == "t2"][0]
        self.assertEqual(t2["model_failures"], 1)

    def test_missing_db_and_bad_params(self) -> None:
        from evals import answer_dashboard as d

        missing = Path(self.tmp.name) / "nope.sqlite"
        with patch.object(d, "DB_PATH", missing):
            page = d._load_log_page(limit="x", offset=-5, status="nope",
                                    window="bad", sort="weird")
        self.assertEqual(page["traces"], [])
        self.assertEqual(page["total"], 0)
        self.assertFalse(page["has_more"])
        self.assertEqual(page["summary"]["total"], 0)


class TestLogDetailV2(_LogDB):
    def test_model_calls_stages_and_tokens(self) -> None:
        from evals import answer_dashboard as d

        with patch.object(d, "DB_PATH", self.db):
            detail = d._load_trace_detail("t2")
        assert detail is not None
        calls = detail["model_calls"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["purpose"], "intent")
        self.assertEqual(calls[0]["total_tokens"], 300)
        self.assertTrue(calls[0]["ok"])
        self.assertFalse(calls[1]["ok"])
        self.assertTrue(calls[1]["optional"])
        self.assertEqual(calls[1]["error_type"], "TimeoutError")
        self.assertEqual(detail["stats"]["total_tokens"], 350)
        self.assertEqual(detail["stats"]["model_ms"], 5900)
        self.assertEqual(detail["stats"]["model_failures"], 1)
        stages = {s["stage"]: s for s in detail["stages"]}
        self.assertEqual(stages["intent"]["ms"], 900)
        self.assertEqual(stages["plan"]["ms"], 5000)
        self.assertAlmostEqual(sum(s["percent"] for s in detail["stages"]), 100.0, places=1)

    def test_running_detail_has_v2_fields(self) -> None:
        from evals import answer_dashboard as d

        with patch.object(d, "DB_PATH", self.db):
            detail = d._load_trace_detail("trun")
        assert detail is not None
        self.assertTrue(detail["running"])
        for key in ("model_calls", "stages"):
            self.assertIn(key, detail)
        self.assertIsInstance(detail["model_calls"], list)
        self.assertIsInstance(detail["stages"], list)

    def test_compare_deltas_and_errors(self) -> None:
        from evals import answer_dashboard as d

        with patch.object(d, "DB_PATH", self.db):
            cmp = d._compare_traces("t1", "t2")
            missing = d._compare_traces("t1", "nope")
        assert cmp is not None
        self.assertEqual(cmp["base"]["trace_id"], "t1")
        self.assertEqual(cmp["candidate"]["trace_id"], "t2")
        self.assertEqual(cmp["deltas"]["latency_ms"], 5000)
        self.assertEqual(cmp["deltas"]["total_tokens"], 50)
        self.assertEqual(cmp["deltas"]["tool_failures"], 1)
        stage_map = {s["stage"]: s for s in cmp["deltas"]["stages"]}
        self.assertEqual(stage_map["plan"]["base_ms"], 0)
        self.assertEqual(stage_map["plan"]["candidate_ms"], 5000)
        self.assertIn("search_chat", cmp["deltas"]["tools_added"])
        self.assertIsNone(missing)


class TestLogPanelRoutes(_LogDB):
    def test_routes_smoke_with_params(self) -> None:
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        from evals import answer_dashboard as d

        async def run() -> None:
            app = web.Application()
            app.router.add_get("/api/logs/traces", d.api_log_traces)
            app.router.add_get("/api/logs/trace/{trace_id}", d.api_log_trace)
            app.router.add_get("/api/logs/compare", d.api_log_compare)
            app.router.add_get("/api/self-repair", d.api_self_repair)
            with patch.object(d, "DB_PATH", self.db):
                async with TestClient(TestServer(app)) as cli:
                    r = await cli.get("/api/logs/traces?limit=2&offset=0&status=all"
                                      "&window=24h&sort=newest&q=")
                    self.assertEqual(r.status, 200)
                    data = await r.json()
                    self.assertEqual(data["total"], 4)
                    self.assertEqual(len(data["traces"]), 2)
                    self.assertTrue(data["has_more"])
                    self.assertIn("summary", data)
                    self.assertIn("facets", data)

                    bad = await cli.get("/api/logs/traces?limit=abc&offset=-9"
                                        "&status=x&window=y&sort=z")
                    self.assertEqual(bad.status, 200)
                    self.assertIn("traces", await bad.json())

                    detail = await cli.get("/api/logs/trace/t2")
                    self.assertEqual(detail.status, 200)
                    dj = await detail.json()
                    self.assertEqual(len(dj["model_calls"]), 2)

                    nf = await cli.get("/api/logs/trace/nope")
                    self.assertEqual(nf.status, 404)

                    cmp = await cli.get("/api/logs/compare?base=t1&candidate=t2")
                    self.assertEqual(cmp.status, 200)
                    self.assertEqual((await cmp.json())["deltas"]["latency_ms"], 5000)
                    missing_arg = await cli.get("/api/logs/compare?base=t1")
                    self.assertEqual(missing_arg.status, 400)
                    missing_trace = await cli.get("/api/logs/compare?base=t1&candidate=nope")
                    self.assertEqual(missing_trace.status, 404)

                    repairs = await cli.get("/api/self-repair?limit=5")
                    self.assertEqual(repairs.status, 200)
                    self.assertIn("repairs", await repairs.json())

        asyncio.run(run())


class TestLogPanelHtmlV2(unittest.TestCase):
    def test_required_markers_and_no_external_assets(self) -> None:
        page = (ROOT / "evals" / "execution_log_panel.html").read_text(encoding="utf-8")
        required = [
            # 原有标记
            "执行时间线", "慢在哪 / 诊断", "总耗时", "模型轮次", "工具循环调用",
            "最慢工具", "/api/logs/traces", "/api/logs/stream", "实时更新中",
            "EventSource", "运行中", "timeline-filters", "复制答复",
            "执行进行中", "5 秒兜底", "fmtDur", "工具循环第", "上次",
            # v2 结构
            "/api/logs/compare", "/api/self-repair", "model_calls", "stages",
            "topbar", "tablist", "role=\"tab\"", "瀑布", "对比",
            "自修复中心", "导出 JSON", "导出 Markdown", "加载更多",
            "工具循环", "原始数据", "概览", "AbortController", "localStorage",
        ]
        for marker in required:
            self.assertIn(marker, page, f"missing marker: {marker}")
        self.assertNotIn("https://cdn", page)
        self.assertNotIn("http://cdn", page)
        self.assertNotIn("<script src=", page)
        self.assertNotIn("<link rel=\"stylesheet\"", page)
        self.assertIn("prefers-reduced-motion", page)
        self.assertNotIn("每 20 秒静默刷新", page)


if __name__ == "__main__":
    unittest.main()
