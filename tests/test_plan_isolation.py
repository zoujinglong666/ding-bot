# -*- coding: utf-8 -*-
"""P1 计划层：单步非法局部隔离、依赖剪除、失败隔离与多步修复。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestPlanPartialRejection(unittest.TestCase):
    def test_invalid_step_isolated_and_dependents_pruned(self) -> None:
        from app.agent_core.planning import plan as planlib

        decision = {"goal": "g", "plan": [
            {"tool": "search_chat", "args": {"days": 1}},
            {"tool": "no_such_tool", "args": {}},
            {"tool": "contacts", "args": {"dept": "$2.部门", "role": "产品经理"}},
        ]}
        plan = planlib.from_intent(
            decision, validator=lambda tool, args: (True, "", args),
            is_registered=lambda name: name in {"search_chat", "contacts"})
        self.assertIsNotNone(plan)
        self.assertEqual([s.tool for s in plan.steps], ["search_chat"])
        self.assertEqual(len(plan.rejected), 2)
        self.assertEqual(plan.rejected[0]["index"], 2)
        data = planlib.to_dict(plan)
        self.assertEqual(len(data["rejected_steps"]), 2)
        self.assertEqual(len(plan.waves()), 1)

    def test_ref_arg_still_validates_other_required_params(self) -> None:
        from app.agent_core.planning import plan as planlib
        from app.runtime import reply_bot
        from app.agent_core.tools.registry import ToolRegistry

        decision = {"goal": "笔画", "plan": [
            {"tool": "contacts", "args": {"scope": "org_members"}},
            {"tool": "run_calculation", "args": {"data": "$1"}},
        ]}

        def validator(tool, args):
            return ToolRegistry(reply_bot.TOOL_REGISTRY).validate_params(tool, args)

        plan = planlib.from_intent(decision, validator=validator,
                                   is_registered=lambda n: n in reply_bot.TOOL_REGISTRY)
        self.assertIsNotNone(plan)
        self.assertEqual([s.tool for s in plan.steps], ["contacts"])
        self.assertEqual(plan.rejected[0]["index"], 2)
        self.assertIn("code", plan.rejected[0]["reason"])

    def test_single_invalid_step_still_returns_none(self) -> None:
        from app.agent_core.planning import plan as planlib

        decision = {"plan": [{"input": {"tool": "search_chat", "days": "二"}}]}
        out = planlib.from_intent(
            decision, validator=lambda tool, args: (False, "bad days", args),
            is_registered=lambda name: True)
        self.assertIsNone(out)

    def test_independent_steps_survive_when_dependency_rejected(self) -> None:
        from app.agent_core.planning import plan as planlib

        decision = {"plan": [
            {"tool": "contacts", "args": {"scope": "search", "name": "A"}},
            {"tool": "send_dm", "args": {"name": "A", "text": "hi"}},
            {"tool": "search_chat", "args": {"days": 1}},
        ]}
        plan = planlib.from_intent(
            decision, is_registered=lambda n: n in {"contacts", "search_chat", "send_dm"},
            write_tools={"send_dm"})
        self.assertEqual([s.tool for s in plan.steps], ["contacts", "search_chat"])
        self.assertEqual([r["index"] for r in plan.rejected], [2])


class TestRunPlanFailureIsolation(unittest.TestCase):
    def test_failure_only_blocks_dependents(self) -> None:
        from app.runtime import reply_bot

        plan = {"need_tools": True, "goal": "g", "steps": [
            {"index": 1, "tool": "contacts", "args": {"name": "bad"}, "depends_on": []},
            {"index": 2, "tool": "contacts", "args": {"name": "good"}, "depends_on": []},
            {"index": 3, "tool": "search_chat", "args": {"keyword": "$1.部门"},
             "depends_on": [1]},
            {"index": 4, "tool": "search_chat", "args": {"days": 1}, "depends_on": [2]},
            {"index": 5, "tool": "search_chat", "args": {"days": 7}, "depends_on": []},
        ]}
        calls: list[str] = []

        async def fake_run(tool, args, ctx, timeout=None):
            calls.append(f"{tool}:{args}")
            if args.get("name") == "bad":
                return ("工具超时", None)
            return ("ok", {"ok": True, "fields": {"部门": "前端组"}})

        with patch.object(reply_bot, "run_tool_structured", fake_run):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                max_replans=0))
        executed = [o for o in obs if o.get("structured")]
        skipped = [o for o in obs if o.get("skipped")]
        self.assertEqual(len(executed), 3)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["step"], 3)
        self.assertIn("未执行", skipped[0]["result"])
        self.assertTrue(any(c.startswith("search_chat:{'days': 7}") for c in calls))

    def test_repair_accepts_list_of_steps(self) -> None:
        from app.runtime import reply_bot

        plan = {"need_tools": True, "goal": "g", "steps": [
            {"index": 1, "tool": "contacts", "args": {"q": "bad"}},
        ]}
        calls: list[str] = []

        async def fake_run(tool, args, ctx, timeout=None):
            calls.append(tool)
            if tool == "contacts":
                return ("失败", None)
            if tool == "search_drive":
                return ("找到文档", {"ok": True, "fields": {"nodeId": "n1"}})
            return ("读完正文", {"ok": True, "fields": {"text": "正文"}})

        async def fake_repair(step, obs, deadline):
            return [
                {"tool": "search_drive", "args": {"query": "排期"}},
                {"tool": "read_doc", "args": {"node": "n1"}},
            ]

        with patch.object(reply_bot, "run_tool_structured", fake_run):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                repair=fake_repair, max_replans=1))
        self.assertEqual(calls, ["contacts", "search_drive", "read_doc"])
        self.assertEqual(sum(1 for o in obs if o.get("structured")), 2)


import json


class TestRunPlanOwnership(unittest.TestCase):
    def test_rejected_steps_are_consumed_as_skipped(self) -> None:
        from app.runtime import reply_bot

        plan = {
            "need_tools": True, "goal": "g", "steps": [],
            "rejected_steps": [
                {"index": 2, "tool": "no_such_tool", "reason": "未注册工具"},
            ],
        }
        emitted: list[tuple] = []
        with patch.object(reply_bot, "journal_emit",
                          side_effect=lambda event, **kw: emitted.append((event, kw))):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                max_replans=0))
        self.assertEqual(len(obs), 1)
        self.assertTrue(obs[0].get("skipped"))
        self.assertTrue(obs[0].get("rejected"))
        self.assertEqual(obs[0].get("step"), 2)
        self.assertIn("未执行", obs[0].get("result") or "")
        self.assertTrue(any(e[0] == "plan.step_rejected" and e[1].get("step") == 2
                            for e in emitted))

    def test_route_failure_blocks_dependents(self) -> None:
        from app.runtime import reply_bot

        plan = {"need_tools": True, "goal": "g", "steps": [
            {"index": 1, "tool": "contacts", "args": {"dept": "我们部门"},
             "depends_on": []},
            {"index": 2, "tool": "search_chat", "args": {"keyword": "$1.部门"},
             "depends_on": [1]},
        ]}
        calls: list[str] = []

        async def fake_route(step, ctx, deadline):
            return {"step": 1, "tool": "contacts", "result": "路由失败示例",
                    "structured": None}

        async def fake_run(tool, args, ctx, timeout=None):
            calls.append(tool)
            return ("ok", {"ok": True, "fields": {}})

        with patch.object(reply_bot, "run_tool_structured", fake_run):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                route_step=fake_route, max_replans=0))
        self.assertEqual(calls, [])
        self.assertEqual(obs[0].get("step"), 1)
        self.assertFalse(obs[0].get("structured"))
        self.assertIn("失败原因", obs[0].get("result") or "")
        self.assertTrue(obs[1].get("skipped"))
        self.assertEqual(obs[1].get("step"), 2)

    def test_artifacts_keyed_by_plan_step_number(self) -> None:
        from app.runtime import reply_bot

        plan = {"need_tools": True, "goal": "g", "steps": [
            {"index": 1, "tool": "contacts", "args": {"name": "bad"},
             "depends_on": []},
            {"index": 2, "tool": "contacts", "args": {"name": "good"},
             "depends_on": []},
            {"index": 3, "tool": "search_chat", "args": {"keyword": "$2.部门"},
             "depends_on": [2]},
        ]}
        seen: list[tuple] = []

        async def fake_run(tool, args, ctx, timeout=None):
            seen.append((tool, dict(args)))
            if args.get("name") == "bad":
                return ("失败", None)
            if tool == "contacts":
                return ("ok", {"ok": True, "fields": {"部门": "前端组"}})
            return ("ok", {"ok": True, "fields": {"text": "x"}})

        with patch.object(reply_bot, "run_tool_structured", fake_run):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                max_replans=0))
        third = [o for o in obs if o.get("step") == 3][0]
        self.assertTrue(third.get("structured"))
        self.assertEqual(third.get("args", {}).get("keyword"), "前端组")
        self.assertIn(("search_chat", {"keyword": "前端组"}), seen)

    def test_multistep_repair_partial_failure_marks_step_failed(self) -> None:
        from app.runtime import reply_bot

        plan = {"need_tools": True, "goal": "g", "steps": [
            {"index": 1, "tool": "contacts", "args": {"q": "bad"},
             "depends_on": []},
            {"index": 2, "tool": "search_chat", "args": {"keyword": "$1.部门"},
             "depends_on": [1]},
        ]}
        calls: list[str] = []

        async def fake_run(tool, args, ctx, timeout=None):
            calls.append(tool)
            if tool == "contacts":
                return ("失败", None)
            if tool == "search_drive":
                return ("找到文档", {"ok": True, "fields": {"nodeId": "n1"}})
            return ("第二步也失败", None)

        async def fake_repair(step, obs, deadline):
            return [
                {"tool": "search_drive", "args": {"query": "排期"}},
                {"tool": "read_doc", "args": {"node": "n1"}},
            ]

        with patch.object(reply_bot, "run_tool_structured", fake_run):
            obs = asyncio.run(reply_bot._run_plan(
                plan, "cid", "张三", "oid", time.monotonic() + 30, "问题",
                repair=fake_repair, max_replans=1))
        self.assertEqual(calls, ["contacts", "search_drive", "read_doc"])
        main = [o for o in obs if o.get("step") == 1 and not o.get("repaired")][0]
        self.assertFalse(main.get("structured"))
        self.assertTrue(main.get("failure"))
        cont = [o for o in obs if o.get("step") == 1 and o.get("repaired")]
        self.assertEqual(len(cont), 1)
        self.assertFalse(cont[0].get("structured"))
        skipped = [o for o in obs if o.get("step") == 2 and o.get("skipped")]
        self.assertEqual(len(skipped), 1)
        self.assertIn("未执行", skipped[0].get("result") or "")


class TestIntentPromptToolParams(unittest.TestCase):
    def test_params_derived_from_registry(self) -> None:
        from app.runtime import reply_bot

        actions, _ = reply_bot._intent_static_head({"contacts", "search_chat", "search_calendar"})
        self.assertIn("contacts(", actions)
        self.assertIn("scope", actions)
        self.assertIn("names", actions)
        self.assertIn("search_chat(", actions)
        self.assertIn("days", actions)
        self.assertIn("search_calendar(", actions)
        # 参数元数据：类型/枚举/槽位/别名说明都由契约派生
        self.assertRegex(actions, r"scope\?: str\{search\|profile\|group\|dept_tree\|org_members\}")
        self.assertIn("[槽位:time]", actions)
        self.assertIn("search_calendar(", actions)
        # 不暴露名单外工具
        self.assertNotIn("send_dm(", actions)


if __name__ == "__main__":
    unittest.main()
