# -*- coding: utf-8 -*-
"""2026-12-24 黄金：中文姓名通用口径 + 通用查人工具（不封专用工具，t19925ba1）。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.common.names import (  # noqa: E402
    chinese_name, chinese_surname, display_contact_name, surname_initial,
)
from app.runtime.reply_bot import TOOL_REGISTRY  # noqa: E402
from app.tools import directory_tools  # noqa: E402


class TestContactNames(unittest.TestCase):
    def test_chinese_surname_ignores_english_name(self) -> None:
        cases = [
            ("陈潘", "陈", "C"), ("CharlesPan(陈潘)", "陈", "C"),
            ("Alex（林厚镇）", "林", "L"), ("Cecilia(李萍)", "李", "L"),
            ("Kai(尹凯)", "尹", "Y"), ("李爱民", "李", "L"),
            ("Quindon(张庆东)", "张", "Z"),
        ]
        for text, want_surname, want_initial in cases:
            self.assertEqual(chinese_surname(text), want_surname, text)
            self.assertEqual(surname_initial(text), want_initial, text)
        self.assertEqual(chinese_name("Alex"), "")
        self.assertEqual(surname_initial("Alex"), "")

    def test_display_contact_name_prefers_chinese(self) -> None:
        self.assertEqual(display_contact_name({"nick": "陈潘", "name": "CharlesPan(陈潘)"}),
                         "陈潘（CharlesPan）")
        self.assertEqual(display_contact_name({"nick": "李爱民", "name": "李爱民"}), "李爱民")
        self.assertEqual(display_contact_name({"nick": "Alex"}), "Alex")

    def test_search_contact_chinese_first_and_generic_limit(self) -> None:
        numerals = "一二三四五六七八九十甲乙丙丁"
        people = {
            f"u{i}": {"userId": f"u{i}", "nick": f"张{numerals[i - 1]}号", "title": "运营"}
            for i in range(1, 15)
        }
        people["u1"]["name"] = "Alex(张一号)"
        with patch.object(directory_tools, "_search_people_raw", AsyncMock(return_value=people)):
            out = asyncio.run(directory_tools._tool_search_contact(
                {"name": "张", "limit": 12}, {}))
        self.assertIn("查到 14 位人员", out)
        self.assertIn("展示前 12 位", out)
        self.assertIn("- 张一号（Alex） | 职位: 运营", out)
        self.assertEqual(out.count("\n- "), 12)
        self.assertNotIn("- Alex(张一号) |", out)

    def test_no_bespoke_surname_tool_added(self) -> None:
        """不为单个问题封装专用工具：通用 contacts 增加通用参数即可。"""
        self.assertNotIn("surname_roster_by_initial", TOOL_REGISTRY)
        spec = TOOL_REGISTRY["contacts"]
        self.assertIn("limit", spec["params"])
        self.assertIn("names", spec["params"])
        self.assertIn("scope", spec["params"])
        self.assertFalse(spec["requires_confirmation"])

    def test_batch_names_concurrent_grouped_and_contract_normalizes(self) -> None:
        """多个姓氏/姓名一次批量并发查（长工具链优化）：按词分组返回，不再逐个姓氏走模型轮次。"""
        calls = []
        active = 0
        peak = 0

        async def fake_raw(query, filter_role=""):
            nonlocal active, peak
            calls.append(query)
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            if query == "钱":
                return {}
            return {f"u-{query}": {
                "userId": f"u-{query}", "nick": f"{query}一", "title": "运营"}}

        with patch.object(directory_tools, "_search_people_raw", side_effect=fake_raw):
            out = asyncio.run(directory_tools._tool_search_contact(
                {"names": ["赵", "钱", "孙", "李", "周"], "limit": 1}, {}))
        self.assertEqual(set(calls), {"赵", "钱", "孙", "李", "周"})
        # 并发执行：同时有多个在途查询（串行时 peak=1）
        self.assertGreaterEqual(peak, 2)
        self.assertIn("并行查询 5 个姓名/姓氏", out)
        self.assertIn("【赵】", out)
        self.assertIn("查到 1 位人员", out)  # limit=1 只展示一位
        self.assertIn("【钱】\n没有找到「钱」", out)

        ok, err, normalized = TOOL_REGISTRY.validate_params(
            "contacts", {"scope": "search", "names": "赵、钱，孙", "limit": 1})
        self.assertTrue(ok, err)
        self.assertEqual(normalized["names"], ["赵", "钱", "孙"])

    def test_dept_tree_bare_ref_resolves_department_not_json(self) -> None:
        """t74c6d5ac：dept_tree 后 dept="$1" 必须解析成部门名，不能塞整段 JSON。"""
        import json
        from app.tools.tool_evidence import _extract_artifacts, _resolve_args, _structured_obs

        tree = json.dumps({"label": "创通易购", "children": [{"label": "董办"}]},
                          ensure_ascii=False)
        struct = _structured_obs(
            "contacts", {"scope": "dept_tree", "include_members": 1}, tree)
        fields = _extract_artifacts(tree, struct)
        self.assertEqual(fields.get("部门"), "创通易购")
        grouped = {"kind": "tree", "data": "$1"}
        self.assertEqual(_resolve_args(grouped, [fields])["data"], tree)
        search = {"scope": "search", "dept": "$1", "limit": 50}
        self.assertEqual(_resolve_args(search, [fields])["dept"], "创通易购")

    def test_huge_department_members_fail_fast_with_subdepartments(self) -> None:
        """一级大部门成员递归会超过工具预算：超限时快速给出子部门而不是跑到超时。"""
        async def boom(*args, **kwargs):
            raise AssertionError("超限部门不应递归 _collect_dept_members")

        with patch.object(directory_tools, "_resolve_dept_target",
                          AsyncMock(return_value=("d1", "创通易购"))), \
                patch.object(directory_tools, "_dept_info",
                             AsyncMock(return_value={"count": 535})), \
                patch.object(directory_tools, "_dept_children",
                             AsyncMock(return_value=[{"deptId": "d2", "name": "事业一部"}])), \
                patch.object(directory_tools, "_collect_dept_members", boom):
            out = asyncio.run(directory_tools._search_dept_members("创通易购"))
        self.assertIn("535", out)
        self.assertIn("超过单次部门成员查询上限", out)
        self.assertIn("不要逐个部门反复调用拼全员", out)
        self.assertIn("事业一部", out)

    def test_contacts_search_requires_filter_in_contract(self) -> None:
        """scope=search 必须带过滤条件：契约层拦截，不让空过滤进入 handler 记成工具失败。"""
        ok, err, _ = TOOL_REGISTRY.validate_params(
            "contacts", {"scope": "search", "limit": 1000})
        self.assertFalse(ok)
        self.assertIn("请提供", err)
        self.assertIn("name", err)
        for args in (
            {"scope": "search", "name": "张"},
            {"scope": "search", "dept": "研发中心"},
            {"scope": "search", "names": "赵、钱"},
            {"scope": "profile"},
            {"scope": "group"},
            {"scope": "dept_tree"},
        ):
            ok, err, _ = TOOL_REGISTRY.validate_params("contacts", args)
            self.assertTrue(ok, (args, err))
        out = asyncio.run(directory_tools._tool_search_contact({}, {}))
        self.assertIn("请提供 name", out)

    def test_planner_invalid_contacts_step_is_replanned_before_execution(self) -> None:
        """规划器产出空过滤 contacts 时，合同校验直接重规划，不执行工具也不记失败。"""
        import time
        from app.runtime import reply_bot

        calls: list[str] = []

        async def fake_text(purpose, **kwargs):
            calls.append(str(kwargs.get("user") or ""))
            if len(calls) == 1:
                return ('{"need_tools":true,"goal":"查全公司名单","steps":['
                        '{"tool":"contacts","args":{"scope":"search","limit":1000},'
                        '"purpose":"拉全员"}]}')
            return ('{"need_tools":false,"goal":"说明通讯录接口限制并建议按部门查",'
                    '"steps":[]}')

        with patch.object(reply_bot, "_langchain_text", AsyncMock(side_effect=fake_text)), \
                patch.object(reply_bot, "decide_planner_tools",
                             AsyncMock(return_value=None)):
            plan = asyncio.run(reply_bot._make_plan(
                "cid-contact-contract", "张三", "全公司所有人姓名笔画最多的人是谁",
                deadline=time.monotonic() + 60, is_admin_user=True,
                intent_hint="", intent_decision={}))
        self.assertEqual(len(calls), 2)
        self.assertIn("不符合工具契约", calls[1])
        self.assertEqual(calls[1].count("请提供 name"), 1)
        self.assertIsNotNone(plan)
        self.assertFalse(plan.get("need_tools"))
        self.assertEqual(plan.get("steps"), [])


if __name__ == "__main__":
    unittest.main()
