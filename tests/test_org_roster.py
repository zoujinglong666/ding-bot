# -*- coding: utf-8 -*-
"""全公司成员只读快照（contacts scope=org_members + run_calculation data）回归。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import code_sandbox  # noqa: E402
from app.runtime import reply_bot  # noqa: E402
from app.tools import directory_tools, org_roster  # noqa: E402


def _resp_children(items):
    return {"success": True, "result": {"deptList": items}}


def _resp_members(names):
    return {"success": True, "deptUserList": [
        {"userInfo": {"name": n, "userId": f"u-{n}"}} for n in names]}


class OrgRosterTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "org_roster.json"
        self.env = patch.dict(os.environ, {"ORG_ROSTER_CACHE": str(self.cache)})
        self.env.start()
        org_roster._BUILDING = False

    async def asyncTearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()
        org_roster._BUILDING = False

    async def test_build_complete_snapshot_and_contacts_scope(self) -> None:
        async def fake_dws(args, timeout=45):
            if args[:3] == ["contact", "dept", "list-children"]:
                did = args[args.index("--ids") + 1]
                if did == "1":
                    return _resp_children([{"deptId": "d1", "deptName": "创通易购"},
                                           {"deptId": "d2", "deptName": "编外"}])
                if did == "d1":
                    return _resp_children([{"deptId": "d3", "deptName": "研发部"}])
                return _resp_children([])
            if args[:3] == ["contact", "dept", "list-members"]:
                ids = args[args.index("--depts") + 1].split(",")
                members = {
                    "d1": ["叶智强", "赖福彬"],
                    "d2": ["外协甲"],
                    "d3": ["叶智强", "陈潘"],
                }
                names = []
                for did in ids:
                    names.extend(members.get(did, []))
                return _resp_members(names)
            return None

        with patch.object(org_roster, "run_dws_json", side_effect=fake_dws):
            snap = await org_roster.ensure_fresh(force=True)
        self.assertIsNotNone(snap)
        self.assertTrue(snap["complete"])
        self.assertEqual(snap["dept_count"], 4)
        self.assertEqual(set(snap["names"]), {"叶智强", "外协甲", "陈潘", "赖福彬"})
        loaded = org_roster.load_snapshot()
        assert loaded is not None
        self.assertEqual(len(loaded["names"]), 4)

        out = await reply_bot._tool_contacts({"scope": "org_members"}, {})
        data = json.loads(out)
        self.assertEqual(data["count"], 4)
        self.assertIn("叶智强", data["names"])

    async def test_incomplete_build_does_not_serve_partial_roster(self) -> None:
        # 根节点永远返回 None -> 构建不完整
        async def always_fail(args, timeout=45):
            return None

        with patch.object(org_roster, "run_dws_json", side_effect=always_fail):
            snap = await org_roster.ensure_fresh(force=True)
        self.assertIsNone(snap)
        self.assertIsNone(org_roster.load_snapshot())
        with patch.object(org_roster, "ensure_fresh", AsyncMock(return_value=None)):
            out = await reply_bot._tool_contacts({"scope": "org_members"}, {})
        self.assertIn("暂不可用", out)

    def test_contact_scope_and_contract_accept_org_members(self) -> None:
        self.assertEqual(directory_tools.contact_scope({"scope": "org_members"}),
                         "org_members")
        ok, err, _ = reply_bot.TOOL_REGISTRY.validate_params(
            "contacts", {"scope": "org_members"})
        self.assertTrue(ok, err)

    def test_whole_org_guard_rejects_per_person_metric(self) -> None:
        from app.agent_core.fast_path import model_allows_fast_path

        q = "你去我们公司找出姓名笔画多的那个人和笔画最少的那个人"
        bad = {"source": "llm", "intent": "whole_org",
               "slots": {"category": "姓名笔画", "time": "当前"}}
        good = {"source": "llm", "intent": "whole_org",
                "slots": {"category": "人数", "time": "今天"}}
        self.assertFalse(model_allows_fast_path("whole_org", bad, "org", q))
        self.assertTrue(model_allows_fast_path("whole_org", good, "org", "全公司有多少人"))

    def test_run_calculation_consumes_snapshot_data_json(self) -> None:
        out = asyncio.run(reply_bot._tool_run_calculation({
            "code": "names = data['names']\nprint(len(names), names[0])",
            "data": json.dumps({"names": ["叶智强", "赖福彬"]}, ensure_ascii=False),
        }, {}))
        self.assertIn("2 叶智强", out)
        out2 = code_sandbox.run(
            "print(sorted(data['nums']))", data={"nums": [3, 1, 2]})
        self.assertEqual(out2, "[1, 2, 3]")


if __name__ == "__main__":
    unittest.main()