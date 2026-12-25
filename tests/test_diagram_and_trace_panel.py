# -*- coding: utf-8 -*-
"""2026-12-25 黄金：tfb1d9da1 复盘（通用绘图可发图 + 部门多候选给人数 + 执行日志面板）。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intent import agent_planning  # noqa: E402
from app.langchain_bridge.chains import CHAIN_DEFAULTS  # noqa: E402
from app.tools import diagram_tools, directory_tools  # noqa: E402
from app.tools.tool_evidence import _structured_obs, _tool_failed  # noqa: E402
from app.runtime import reply_bot  # noqa: E402


class TestDiagramTool(unittest.TestCase):
    def test_generic_diagram_tool_registered_readonly(self) -> None:
        spec = reply_bot.TOOL_REGISTRY["render_diagram"]
        self.assertFalse(spec["requires_confirmation"])
        self.assertNotIn("render_diagram", reply_bot.WRITE_TOOLS)
        self.assertNotIn("render_diagram", reply_bot.OWNER_ONLY_TOOLS)
        for key in ("kind", "title", "data"):
            self.assertIn(key, spec["params"])
        # 不给单个问题封装专用工具，但能力注册表把绘图归到 image_gen
        from app.agent_core.capabilities import CAPABILITIES
        self.assertIn("render_diagram", CAPABILITIES["image_gen"].tools)

    def test_planner_prompt_and_budget_cover_diagram_loop(self) -> None:
        self.assertIn("render_diagram", agent_planning.PLANNER_SYSTEM)
        self.assertIn("dept_tree", agent_planning.PLANNER_SYSTEM)
        self.assertIn("render_diagram", agent_planning.PLANNER_TOOL_HINTS)
        self.assertGreaterEqual(CHAIN_DEFAULTS["planner"]["max_tokens"], 1200)
        msgs = reply_bot.build_messages("c1", "测试", "画组织架构图")
        system = msgs[0]["content"]
        self.assertIn("render_diagram", system)
        self.assertIn("dept_tree", system)

    def test_render_tree_flow_bar_outputs_png(self) -> None:
        tree = {"label": "人力资源部", "count": 34, "manager": "张三",
                "children": [{"label": "HRBP", "count": 15,
                              "children": [{"label": "HRBP一组"}]},
                             {"label": "COE", "count": 7}]}
        cases = [
            ("tree", json.dumps(tree, ensure_ascii=False), 4),
            ("flow", "查数据\n绘图\n发送图片", 3),
            ("bar", json.dumps({"HRBP": 15, "COE": 7}, ensure_ascii=False), 2),
        ]
        for kind, data, expected in cases:
            png, count = diagram_tools.render_diagram(kind, "测试图", data)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"), kind)
            self.assertEqual(count, expected, kind)

    def test_outline_tree_parser(self) -> None:
        root = diagram_tools.parse_tree("- 公司\n  - 人力资源部\n    - HRBP\n  - 研发中心", "架构")
        self.assertEqual(root["label"], "架构")
        self.assertEqual([c["label"] for c in root["children"]], ["公司"])
        self.assertEqual([c["label"] for c in root["children"][0]["children"]],
                         ["人力资源部", "研发中心"])

    def test_render_diagram_tool_returns_markdown_and_fields(self) -> None:
        async def fake_upload(_data):
            return "https://img.example.com/org.png"

        with patch.object(diagram_tools, "_upload_png", fake_upload):
            text = asyncio.run(diagram_tools.tool_render_diagram(
                {"kind": "tree", "title": "组织架构",
                 "data": json.dumps({"label": "A", "children": [{"label": "B"}]},
                                    ensure_ascii=False)}, {}))
        self.assertIn("![组织架构](https://img.example.com/org.png)", text)
        struct = _structured_obs("render_diagram", {"kind": "tree"}, text)
        self.assertEqual(struct["fields"]["图片地址"], "https://img.example.com/org.png")
        self.assertFalse(_tool_failed(text))

    def test_dept_tree_artifact_can_fill_render_diagram_data(self) -> None:
        from app.tools.tool_evidence import _extract_artifacts, _resolve_args

        tree_json = '{"label":"人力资源部","children":[{"label":"HRBP"}]}'
        struct = _structured_obs(
            "contacts", {"scope": "dept_tree", "dept": "创通易购-人力资源部"}, tree_json)
        fields = _extract_artifacts(tree_json, struct)
        self.assertEqual(fields.get("data"), tree_json)
        resolved = _resolve_args({"kind": "tree", "data": "$1"}, [fields])
        self.assertEqual(resolved["data"], tree_json)

    def test_render_diagram_tool_failure_is_loud_and_not_evidence(self) -> None:
        async def fail_upload(_data):
            return None

        with patch.object(diagram_tools, "_upload_png", fail_upload):
            text = asyncio.run(diagram_tools.tool_render_diagram(
                {"kind": "flow", "data": "a\nb"}, {}))
        self.assertTrue(text.startswith(diagram_tools.FAIL_PREFIX))
        self.assertTrue(_tool_failed(text))


class TestDeptAmbiguityCounts(unittest.TestCase):
    def test_describe_candidates_lists_counts(self) -> None:
        candidates = [
            ("971032706", "创通易购-人力资源部-HRBP"),
            ("1005487044", "创通易购-人力资源部-HRBP-HRBP一组"),
        ]
        counts = {"971032706": 15, "1005487044": 6}

        async def fake_search(_dept):
            return candidates

        async def fake_count(did):
            return counts.get(did)

        with patch.object(directory_tools, "_dept_search_candidates", fake_search), \
                patch.object(directory_tools, "_dept_member_count", fake_count):
            out = asyncio.run(directory_tools.describe_dept_candidates("HR"))
        self.assertIn("匹配到 2 个部门", out)
        self.assertIn("HRBP（deptId: 971032706）：15 人", out)
        self.assertIn("HRBP一组（deptId: 1005487044）：6 人", out)

    def test_dept_tree_builds_nested_json_without_manager_duplicate(self) -> None:
        infos = {
            "10": {"deptId": "10", "name": "人力资源部", "path": "公司-人力资源部",
                   "managers": ["张三"], "count": 10},
            "11": {"deptId": "11", "name": "HRBP", "path": "公司-人力资源部-HRBP",
                   "managers": [], "count": 4},
        }
        children = {"10": [{"deptId": "11", "name": "HRBP"}], "11": []}
        members = {"10": [
            {"name": "张三", "title": "总监"},
            {"name": "李四", "title": "专员"},
        ], "11": [{"name": "王五", "title": "HRBP"}]}

        async def fake_info(did):
            return infos.get(did, {})

        async def fake_children(did):
            return children.get(did, [])

        async def fake_members(did):
            return members.get(did, [])

        with patch.object(directory_tools, "_dept_info", fake_info), \
                patch.object(directory_tools, "_dept_children", fake_children), \
                patch.object(directory_tools, "_dept_members_direct", fake_members):
            tree = asyncio.run(directory_tools.build_dept_tree(
                "10", include_members=True, depth=2))
        self.assertEqual(tree["label"], "人力资源部")
        self.assertEqual(tree["count"], 10)
        labels = [c["label"] for c in tree["children"]]
        self.assertIn("李四 · 专员", labels)
        self.assertNotIn("张三 · 总监", labels)  # 负责人已在卡片上，不重复画
        sub = [c for c in tree["children"] if c["label"] == "HRBP"][0]
        self.assertEqual(sub["count"], 4)

    def test_dept_members_handler_answers_counts_on_ambiguity(self) -> None:
        async def fake_search(_query, _ctx):
            return ("「HR」匹配到 7 个部门，请用完整部门路径再问一次：\n"
                    "- 创通易购-人力资源部-HRBP（deptId: 971032706）")

        async def fake_summary(_dept):
            return "「HR」匹配到 1 个部门，各部门人数如下（含子部门）：\n- HRBP：15 人"

        with patch.object(reply_bot, "_tool_search_contact", fake_search), \
                patch.object(reply_bot, "describe_dept_candidates", fake_summary):
            ans = asyncio.run(reply_bot.maybe_answer_dept_members(
                "c1", "测试", "HR人数有多少", time.monotonic() + 30,
                "u1", {"dept": "HR", "answer_shape": "count"}))
        self.assertIn("HRBP：15 人", ans)


class TestExecutionLogPanel(unittest.TestCase):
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
        conn.execute(
            "INSERT INTO request_traces(trace_id,ts,chat_id,sender,sender_id,latency_ms,"
            "intent,plan_tools,tools,tool_failures,write_denied,rate_limited,error) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tdeadbeef", "2026-12-25T10:34:59", "c1", "邹京龙", "u1", 120655,
             "multi_task", "[]", '["contacts", "contacts"]', 1, 0, 0, ""))
        events = [
            ("2026-12-25T10:32:58.974", "turn.started", {"source": "group"}),
            ("2026-12-25T10:33:13.153", "model.called",
             {"purpose": "intent", "model": "m", "latency_ms": 13657, "ok": True,
              "total_tokens": 900}),
            ("2026-12-25T10:33:24.079", "model.called",
             {"purpose": "planner", "model": "m", "latency_ms": 8500, "ok": True,
              "total_tokens": 600}),
            ("2026-12-25T10:34:02.641", "tool.completed",
             {"tool": "contacts", "latency_ms": 31141, "evidence_ok": True}),
            ("2026-12-25T10:34:29.593", "tool.failed",
             {"tool": "contacts", "latency_ms": 22594, "evidence_ok": False}),
            ("2026-12-25T10:34:59.637", "stage.completed",
             {"stage": "plan", "latency_ms": 106375, "action": "stop"}),
            ("2026-12-25T10:34:59.637", "turn.answered",
             {"question": "生成组织架构图并回答人数",
              "answer": "（处理时间已用完，先回复到这里）"}),
        ]
        for ts, ev, payload in events:
            conn.execute(
                "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
                (ts, ev, "tdeadbeef", json.dumps(payload, ensure_ascii=False)))
        conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)",
                     ("2026-12-25T10:34:59", "[trace=tdeadbeef] plan timeout"))
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_trace_detail_stats_diagnosis_timeline(self) -> None:
        from evals import answer_dashboard as d
        with patch.object(d, "DB_PATH", self.db):
            traces = d._load_log_traces(limit=10)
            self.assertEqual(len(traces), 1)
            self.assertEqual(traces[0]["trace_id"], "tdeadbeef")
            self.assertEqual(traces[0]["question"], "生成组织架构图并回答人数")
            detail = d._load_trace_detail("tdeadbeef")
        self.assertEqual(detail["stats"]["total_ms"], 120655)
        self.assertEqual(detail["stats"]["model_rounds"], 2)
        self.assertEqual(detail["stats"]["tool_failures"], 1)
        self.assertEqual(detail["stats"]["slowest_tool_ms"], 31141)
        self.assertEqual(detail["stats"]["slowest_tool_name"], "通讯录查询")
        self.assertEqual(len(detail["tool_loops"]), 2)
        self.assertEqual(detail["tool_loops"][1]["status"], "error")
        self.assertEqual(detail["tool_loops"][1]["tool_cn"], "通讯录查询")
        self.assertEqual(len(detail["events"]), 7)
        titles = [e["title"] for e in detail["events"]]
        self.assertIn("模型调用", titles)
        self.assertIn("工具循环 #2 失败：通讯录查询", titles)
        summaries = " ".join(e["summary"] for e in detail["events"])
        self.assertIn("用途：意图识别", summaries)
        self.assertIn("工具：通讯录查询", summaries)
        self.assertNotIn("purpose=", summaries)
        diag = " ".join(x["title"] + x["detail"] for x in detail["diagnosis"])
        self.assertIn("阶段「计划执行」耗时 1分46.38秒", diag)
        self.assertIn("工具失败 1 次（通讯录查询）", diag)
        self.assertIn("处理时间上限", diag)
        self.assertEqual(detail["console"], ["[trace=tdeadbeef] plan timeout"])

    def test_log_panel_html_served_content(self) -> None:
        page = (ROOT / "evals" / "execution_log_panel.html").read_text(encoding="utf-8")
        for marker in ("执行时间线", "慢在哪 / 诊断", "总耗时", "模型轮次", "工具循环调用",
                       "最慢工具", "/api/logs/traces", "每 20 秒静默刷新",
                       "fmtDur", "工具循环第", "上次"):
            self.assertIn(marker, page)


if __name__ == "__main__":
    unittest.main()
