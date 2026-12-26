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
from datetime import timedelta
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

    def test_dept_tree_deadline_returns_partial_marked_truncated(self) -> None:
        async def slow_info(did):
            await asyncio.sleep(0.2)
            return {"deptId": did, "name": did, "count": 1}

        async def slow_children(did):
            await asyncio.sleep(0.2)
            return [{"deptId": "child", "name": "子部门"}] if did == "root" else []

        async def slow_members(did):
            await asyncio.sleep(0.2)
            return []

        with patch.object(directory_tools, "_dept_info", slow_info), \
                patch.object(directory_tools, "_dept_children", slow_children), \
                patch.object(directory_tools, "_dept_members_direct", slow_members):
            started = time.monotonic()
            tree = asyncio.run(directory_tools.build_dept_tree(
                "root", include_members=True, depth=3, deadline_s=0.3))
            elapsed = time.monotonic() - started
        self.assertTrue(tree.get("truncated"))
        self.assertIn("未展示部分未编造", str(tree.get("note") or ""))
        self.assertLess(elapsed, 1.2, "墙钟预算应让全公司树快速返回部分结果而不是等到 90s 超时")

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
        async def fake_resolve(_dept):
            return ("「HR」匹配到 7 个部门，请用完整部门路径再问一次：\n"
                    "- 创通易购-人力资源部-HRBP（deptId: 971032706）")

        async def fake_summary(_dept):
            return "「HR」匹配到 1 个部门，各部门人数如下（含子部门）：\n- HRBP：15 人"

        with patch.object(reply_bot, "_resolve_dept_target", fake_resolve), \
                patch.object(reply_bot, "describe_dept_candidates", fake_summary):
            ans = asyncio.run(reply_bot.maybe_answer_dept_members(
                "c1", "测试", "HR人数有多少", time.monotonic() + 30,
                "u1", {"dept": "HR", "answer_shape": "count"}))
        self.assertIn("HRBP：15 人", ans)

    def test_dept_count_uses_member_count_not_full_member_list(self) -> None:
        calls: list[str] = []

        async def fake_resolve(dept):
            calls.append("resolve:" + dept)
            return ("473947875", "人力资源部")

        async def fake_count(dept_id):
            calls.append("count:" + dept_id)
            return 34

        async def boom(_query, _ctx):
            raise AssertionError("只问人数不应递归拉全量成员列表")

        with patch.object(reply_bot, "_resolve_dept_target", fake_resolve), \
                patch.object(reply_bot, "_dept_member_count", fake_count), \
                patch.object(reply_bot, "_tool_search_contact", boom):
            ans = asyncio.run(reply_bot.maybe_answer_dept_members(
                "c1", "测试", "人力资源部有多少人", time.monotonic() + 30,
                "u1", {"dept": "人力资源部", "answer_shape": "count"}))
        self.assertIn("34 位成员", ans)
        self.assertEqual(calls, ["resolve:人力资源部", "count:473947875"])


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
                     ("2026-12-25T10:34:02.640", "[TOOL] contacts -> 姓名：张三 职位：测试"))
        conn.execute("INSERT INTO console_logs(ts,line) VALUES(?,?)",
                     ("2026-12-25T10:34:29.591",
                      "[TOOL] contacts -> 工具执行超时（超过 21.27 秒未返回，已取消）"))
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
        loop1, loop2 = detail["tool_loops"]
        self.assertEqual(loop2["status"], "error")
        self.assertEqual(loop2["tool_cn"], "通讯录查询")
        self.assertIn("张三", loop1["result_preview"])
        self.assertEqual(loop2["failure_kind"], "timeout")
        self.assertTrue(loop2["budget_limited"])
        self.assertAlmostEqual(loop2["timeout_s"], 21.27)
        self.assertIn("21.27 秒内没有返回", loop2["failure_reason"])
        self.assertIn("150 秒", loop2["suggestion"])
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
        self.assertIn("工具调用失败：通讯录查询（第 2 轮）", diag)
        self.assertIn("失败原因：工具调用超时", diag)
        self.assertIn("处理建议：已把多任务子任务预算从 75 秒提升到 150 秒", diag)
        self.assertIn("触发处理时间上限", diag)
        self.assertIn("已提升多任务子任务预算至 150 秒", diag)
        self.assertEqual(len(detail["console"]), 3)
        self.assertIn("[trace=tdeadbeef] plan timeout", detail["console"])

    def test_log_panel_html_served_content(self) -> None:
        page = (ROOT / "evals" / "execution_log_panel.html").read_text(encoding="utf-8")
        for marker in ("执行时间线", "慢在哪 / 诊断", "总耗时", "模型轮次", "工具循环调用",
                       "最慢工具", "/api/logs/traces", "/api/logs/stream",
                       "实时更新中", "EventSource", "运行中", "timeline-filters",
                       "复制答复", "执行进行中", "5 秒兜底", "fmtDur", "工具循环第", "上次"):
            self.assertIn(marker, page)
        self.assertNotIn("每 20 秒静默刷新", page)
        server = (ROOT / "evals" / "answer_dashboard.py").read_text(encoding="utf-8")
        self.assertIn("/api/logs/stream", server)
        self.assertIn("api_log_stream", server)

    def test_running_trace_is_visible_and_detail_is_live(self) -> None:
        from datetime import datetime
        from evals import answer_dashboard as d

        now = datetime.now()
        start_ts = (now - timedelta(seconds=3)).isoformat(timespec="milliseconds")
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            (start_ts, "turn.started", "tlive",
             json.dumps({"source": "dingtalk_group", "question_len": 16},
                        ensure_ascii=False)))
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            ((now - timedelta(seconds=2)).isoformat(timespec="milliseconds"),
             "trigger.message", "tlive",
             json.dumps({"actor": "张三", "evidence": {"question_len": 16}},
                        ensure_ascii=False)))
        conn.execute(
            "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
            ((now - timedelta(seconds=1)).isoformat(timespec="milliseconds"),
             "tool.called", "tlive",
             json.dumps({"tool": "contacts", "args": {"name": "张三"}},
                        ensure_ascii=False)))
        conn.commit()
        conn.close()
        with patch.object(d, "DB_PATH", self.db):
            traces = d._load_log_traces(limit=10)
            rev1 = d._load_log_revision("tlive")
            detail = d._load_trace_detail("tlive")
            conn = sqlite3.connect(self.db)
            conn.execute(
                "INSERT INTO journal_events(ts,event,trace_id,payload) VALUES(?,?,?,?)",
                (now.isoformat(timespec="milliseconds"), "tool.completed", "tlive",
                 json.dumps({"tool": "contacts", "latency_ms": 1000,
                             "evidence_ok": True}, ensure_ascii=False)))
            conn.commit()
            conn.close()
            rev2 = d._load_log_revision("tlive")
        live = [t for t in traces if t["trace_id"] == "tlive"]
        self.assertTrue(live)
        self.assertEqual(live[0]["status"], "running")
        self.assertEqual(live[0]["sender"], "张三")
        assert detail is not None
        self.assertTrue(detail["running"])
        self.assertEqual(detail["stats"]["tool_calls"], 1)
        self.assertIn("执行进行中", " ".join(x["title"] for x in detail["diagnosis"]))
        self.assertGreater(rev2["journal"], rev1["journal"])
        self.assertEqual(rev2["traces"], rev1["traces"])


class TestToolFailureHandling(unittest.TestCase):
    def test_timeout_message_is_chinese_and_actionable(self) -> None:
        from app.agent_core.execution.tool_executor import execute_tool

        async def slow():
            await asyncio.sleep(1)
            return "never"

        result = asyncio.run(execute_tool(slow, 0.05))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "timeout")
        self.assertIn("工具执行超时", result.output)
        self.assertIn("0.05 秒", result.output)
        self.assertNotIn("0.05s", result.output)

    def test_failure_classification_answers_why_and_what_next(self) -> None:
        from app.tools.tool_evidence import classify_tool_failure

        timeout = classify_tool_failure("工具执行超时（超过 21.27 秒未返回，已取消）")
        self.assertEqual(timeout["kind"], "timeout")
        self.assertIn("21.27 秒", timeout["reason"])
        self.assertTrue(timeout["suggestion"])
        perm = classify_tool_failure("只有管理员可以查询")
        self.assertEqual(perm["kind"], "permission")
        self.assertIn("管理员", perm["suggestion"])
        empty = classify_tool_failure("没有找到「HR」相关的部门")
        self.assertEqual(empty["kind"], "empty")
        self.assertIn("完整路径", empty["suggestion"])
        upstream = classify_tool_failure("查询失败（无权限或服务异常）")
        self.assertEqual(upstream["kind"], "upstream")
        render = classify_tool_failure("图表生成失败：上传图床失败")
        calc = classify_tool_failure("计算失败：语法错误：invalid syntax（第 1 行）")
        self.assertEqual(calc["kind"], "code_error")
        self.assertIn("参数引用", calc["suggestion"])
        self.assertEqual(render["kind"], "render")

        # 失败判定只有一个归属：证据门禁 / 缓存 / ToolResult 读同一张 _FAILURE_RULES
        from app.agent_core.tool_result import ToolResult
        from app.tools.tool_evidence import tool_result_ok
        for bad in ("工具执行超时（超过 1 秒未返回，已取消）",
                    "没有找到「HR」相关的部门", "参数校验失败：缺少 code",
                    "计算失败：语法错误", "图表生成失败：上传图床失败"):
            self.assertFalse(tool_result_ok(bad), bad)
            self.assertFalse(ToolResult.from_legacy("x", bad).ok, bad)
        for good in ("查到 10 位人员（仅公开字段）：\n- 张三 | 职位: 运营",
                     "查到「研发中心」含子部门共 5 位成员（仅公开字段）"):
            self.assertTrue(tool_result_ok(good), good)
            self.assertTrue(ToolResult.from_legacy("x", good).ok, good)

    def test_embedded_plan_reference_is_unresolved(self) -> None:
        """$N 嵌在代码/文本里（如 members = $2）无法解析，必须判未执行而不是带字面量硬跑。"""
        from app.tools.tool_evidence import _has_unresolved, _unresolved_refs
        self.assertTrue(_has_unresolved({"code": "members = $2\nprint(members)"}))
        self.assertIn("$2", _unresolved_refs({"code": "members = $2\nprint(members)"}))
        # 已无引用的普通参数不误判
        self.assertFalse(_has_unresolved({"name": "张三", "dept": "研发中心"}))

    def test_run_tool_impl_logs_failure_reason_args_and_budget(self) -> None:
        from app.agent_core.execution.tool_executor import ToolExecution

        events: list[tuple[str, dict]] = []

        async def fake_exec(_runner, _timeout):
            return ToolExecution("工具执行超时（超过 21.27 秒未返回，已取消）", False, "timeout")

        with patch.object(reply_bot, "execute_tool", fake_exec), \
                patch.object(reply_bot, "journal_emit",
                             lambda ev, **kw: events.append((ev, kw))):
            text, struct = asyncio.run(reply_bot._run_tool_impl(
                "contacts", {"scope": "search", "dept": "HR"},
                {"chat_id": "c1", "sender": "测试", "sender_id": "u1", "question": "HR人数"},
                timeout=21.27))
        self.assertIsNone(struct)
        self.assertIn("工具执行超时", text)
        failed = [kw for ev, kw in events if ev == "tool.failed"]
        self.assertEqual(len(failed), 1)
        payload = failed[0]
        self.assertEqual(payload["failure_kind"], "timeout")
        self.assertEqual(payload["args"], {"scope": "search", "dept": "HR"})
        self.assertTrue(payload["budget_limited"])
        self.assertEqual(payload["timeout_s"], 21.27)
        self.assertIn("21.27 秒内没返回", payload["error"])
        self.assertIn("剩余时间预算不足", payload["error"])
        self.assertIn("150", payload["suggestion"])
        called = [kw for ev, kw in events if ev == "tool.called"]
        self.assertEqual(called[0]["args"]["dept"], "HR")

    def test_same_tool_same_args_timeout_not_waited_twice_in_turn(self) -> None:
        from app.agent_core.execution.tool_executor import ToolExecution

        events: list[tuple[str, dict]] = []
        exec_calls = 0

        async def fake_exec(_runner, _timeout):
            nonlocal exec_calls
            exec_calls += 1
            return ToolExecution("工具执行超时（超过 90.00 秒未返回，已取消）", False, "timeout")

        ctx = {"chat_id": "c1", "sender": "测试", "sender_id": "u1", "question": "组织架构"}

        async def scenario():
            token = reply_bot.TRACE_DATA.set({"tools": [], "tool_failures": 0})
            try:
                first = await reply_bot._run_tool_impl(
                    "contacts", {"scope": "dept_tree", "dept": "创通易购"},
                    ctx, timeout=90)
                second = await reply_bot._run_tool_impl(
                    "contacts", {"scope": "dept_tree", "dept": "创通易购"},
                    ctx, timeout=90)
                other = await reply_bot._run_tool_impl(
                    "contacts", {"scope": "dept_tree", "dept": "人力资源部"},
                    ctx, timeout=90)
                return first, second, other
            finally:
                reply_bot.TRACE_DATA.reset(token)

        with patch.object(reply_bot, "execute_tool", fake_exec), \
                patch.object(reply_bot, "journal_emit",
                             lambda ev, **kw: events.append((ev, kw))):
            first, second, other = asyncio.run(scenario())
        self.assertIsNone(first[1])
        self.assertIsNone(second[1])
        self.assertIn("本轮相同参数已调用并超时过", second[0])
        # 第一次超时 + 换参数那次正常执行 = 2 次；第二次同参数不重复等待
        self.assertEqual(exec_calls, 2)
        self.assertIsNone(other[1])
        reused = [kw for ev, kw in events if ev == "tool.reused_timeout"]
        self.assertEqual(len(reused), 1)
        self.assertEqual(reused[0]["args"]["dept"], "创通易购")
        self.assertEqual(reused[0]["tool"], "contacts")

    def test_multi_task_budget_raised(self) -> None:
        self.assertGreaterEqual(reply_bot.MULTI_TASK_SUBTASK_BUDGET, 150.0)

    def test_tool_route_timeout_is_optional_not_model_error(self) -> None:
        from unittest.mock import AsyncMock

        events: list[tuple[str, dict]] = []

        class FakeCompletions:
            async def create(self, **_kwargs):
                raise TimeoutError()

        class FakeClient:
            chat = type("C", (), {"completions": FakeCompletions()})()

        with patch.object(reply_bot, "_langchain_text", AsyncMock(return_value=None)), \
                patch.object(reply_bot, "ai_client", FakeClient()), \
                patch.object(reply_bot, "_note_model_error") as note_error, \
                patch.object(reply_bot, "journal_emit",
                             lambda ev, **kw: events.append((ev, kw))):
            scores, ok = asyncio.run(reply_bot._tool_choice_llm(
                "查一下通讯录", ["contacts"]))
        self.assertEqual((scores, ok), ({}, False))
        note_error.assert_not_called()
        self.assertGreaterEqual(reply_bot.DECISION_TIMEOUT, 5.0)
        self.assertTrue(any(ev == "decision.route_failed" and kw.get("error_type") == "TimeoutError"
                            for ev, kw in events))

    def test_optional_model_failure_is_warning_in_log_panel(self) -> None:
        from evals import answer_dashboard as d

        payload = {"purpose": "tool_choice", "ok": False, "error_type": "TimeoutError",
                   "model": "m", "latency_ms": 5000}
        self.assertEqual(d._event_status("model.called", payload), "warn")
        summary = d._event_summary("model.called", payload)
        self.assertIn("可选辅助环节，已降级", summary)
        self.assertIn("TimeoutError", summary)
        notes = d._diagnose_trace({}, {}, [{"event": "model.called", "payload": payload}], "")
        self.assertEqual(notes[0]["level"], "warn")
        self.assertIn("可选辅助模型调用失败", notes[0]["title"])
        self.assertIn("不影响本轮证据与答复", notes[0]["detail"])
        hard = {"purpose": "intent", "ok": False, "error_type": "TimeoutError",
                "model": "m", "latency_ms": 5000}
        self.assertEqual(d._event_status("model.called", hard), "error")
        cancelled = {"purpose": "rag_rerank", "ok": False,
                     "error_type": "CancelledError", "cancelled": True,
                     "model": "m", "latency_ms": 3000}
        self.assertEqual(d._event_status("model.called", cancelled), "warn")
        self.assertIn("已取消", d._event_summary("model.called", cancelled))
        self.assertIn("非模型故障", d._event_summary("model.called", cancelled))
        c_notes = d._diagnose_trace({}, {}, [{"event": "model.called", "payload": cancelled}], "")
        self.assertEqual(c_notes[0]["level"], "warn")
        self.assertIn("模型调用已取消", c_notes[0]["title"])
        self.assertIn("非模型故障", c_notes[0]["detail"])

    def test_model_gateway_marks_cancelled_error(self) -> None:
        from app.integrations import model_gateway as gw

        events: list[tuple[str, dict]] = []
        with patch.object(gw, "journal_emit",
                          lambda ev, **kw: events.append((ev, kw))):
            gw._emit_model_called(
                purpose="rag_rerank", chain=["m"], trace={}, started=time.monotonic(),
                response=None, error=asyncio.CancelledError())
        payload = [kw for ev, kw in events if ev == "model.called"][0]
        self.assertTrue(payload["cancelled"])
        self.assertEqual(payload["error_type"], "CancelledError")


if __name__ == "__main__":
    unittest.main()
