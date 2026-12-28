# -*- coding: utf-8 -*-
"""性别筛选回归：问「女运维」不能把男的列进来。

线上反馈（2026-12-08）：用户问「我们部门的女运维有那几个」，
机器人向上查到 3 位（曾伟诚 男 / 吴亮 女 / Jane 女），性别条件完全失效。
根因：gender 槽位只在意图层存在，查询链路（本级 → 上级 → 部门名回退）
没有任何一处真正按性别过滤。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import directory_tools as dt  # noqa: E402
from app.runtime import reply_bot  # noqa: E402

PEOPLE = [
    {"name": "曾伟诚", "title": "网络运维", "gender": "1", "userId": "u1"},
    {"name": "吴亮", "title": "实施运维工程师", "gender": "2", "userId": "u2"},
    {"name": "Jane（程伊苗）", "title": "实施运维工程师", "gender": "2", "userId": "u3"},
]


def _members_from_people() -> list[dict]:
    return [{"name": p["name"], "userId": p["userId"],
             "title": p["title"], "gender": ""} for p in PEOPLE]


class TestPersonGenderEncoding(unittest.TestCase):
    """钉钉性别字段编码不统一，必须都能认。"""

    def test_known_encodings(self) -> None:
        self.assertEqual(dt._person_gender({"gender": "1"}), "男")
        self.assertEqual(dt._person_gender({"gender": "2"}), "女")
        self.assertEqual(dt._person_gender({"gender": "男"}), "男")
        self.assertEqual(dt._person_gender({"gender": "女"}), "女")
        self.assertEqual(dt._person_gender({"sex": "female"}), "女")
        self.assertEqual(dt._person_gender({"sex": "M"}), "男")

    def test_unknown_is_empty(self) -> None:
        self.assertEqual(dt._person_gender({}), "")
        self.assertEqual(dt._person_gender({"gender": ""}), "")
        self.assertEqual(dt._person_gender({"gender": "0"}), "")


class TestRoleMembersInDeptGender(unittest.TestCase):
    """部门内按职位取人时必须尊重性别。"""

    def _run(self, gender: str):
        with patch.object(dt, "_resolve_dept_target",
                          AsyncMock(return_value=("d1", "创通易购-数据信息中心"))), \
                patch.object(dt, "_collect_dept_members",
                             AsyncMock(return_value={"direct": _members_from_people(),
                                                     "all": _members_from_people(),
                                                     "children": []})), \
                patch.object(dt, "_search_people_by_title",
                             AsyncMock(return_value=list(PEOPLE))):
            return asyncio.run(dt._find_role_members_in_dept(
                "创通易购-数据信息中心", "运维", gender))

    def test_female_only(self) -> None:
        result = self._run("女")
        names = [m["name"] for m in result["members"]]
        self.assertEqual(len(names), 2, names)
        self.assertNotIn("曾伟诚", names)
        self.assertIn("吴亮", names)
        self.assertIn("Jane（程伊苗）", names)

    def test_male_only(self) -> None:
        names = [m["name"] for m in self._run("男")["members"]]
        self.assertEqual(names, ["曾伟诚"])

    def test_no_gender_returns_all(self) -> None:
        self.assertEqual(len(self._run("")["members"]), 3)


class TestGenderOverrides(unittest.TestCase):
    """通讯录接口不返回性别，本地映射是当前唯一可靠的补充数据源。"""

    def test_local_mapping_wins_over_api_field(self) -> None:
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "employee_gender.json"
            path.write_text(json.dumps({"曾伟诚": "女", "CYX9102": "男"},
                                       ensure_ascii=False), encoding="utf-8")
            with patch.object(dt, "_GENDER_FILE", path):
                dt._GENDER_CACHE.update({"mtime": None, "data": {}})
                self.assertEqual(dt._person_gender({"gender": "1"}, "曾伟诚"), "女")
                # 映射里没有的人仍按接口字段（1=男）走
                self.assertEqual(dt._person_gender({"gender": "1"}, "吴亮"), "男")
                self.assertEqual(dt._person_gender({"jobNumber": "CYX9102"}), "男")
        dt._GENDER_CACHE.update({"mtime": None, "data": {}})

    def test_missing_file_is_noop(self) -> None:
        with patch.object(dt, "_GENDER_FILE", Path("nonexistent/gender.json")):
            dt._GENDER_CACHE.update({"mtime": None, "data": {}})
            self.assertEqual(dt._person_gender({"gender": "2"}, "谁"), "女")
        dt._GENDER_CACHE.update({"mtime": None, "data": {}})


class TestSearchContactGender(unittest.TestCase):
    """无部门限定时（「公司有几个女运维」）同样要过滤。"""

    def _people(self):
        return {p["userId"]: p for p in PEOPLE}

    def test_role_with_gender(self) -> None:
        with patch.object(dt, "_search_people_raw",
                          AsyncMock(return_value=self._people())):
            out = asyncio.run(dt._tool_search_contact(
                {"role": "运维", "gender": "女"}, {}))
        self.assertIn("吴亮", out)
        self.assertIn("Jane", out)
        self.assertNotIn("曾伟诚", out)

    def test_no_match_is_honest(self) -> None:
        only_male = {"u1": PEOPLE[0]}
        with patch.object(dt, "_search_people_raw", AsyncMock(return_value=only_male)):
            out = asyncio.run(dt._tool_search_contact(
                {"role": "运维", "gender": "女"}, {}))
        self.assertIn("没有找到性别为「女」", out)
        self.assertNotIn("曾伟诚", out)


class TestDeptMembersGender(unittest.TestCase):
    """部门成员查询带性别（运维组的女生有几个）。"""

    def test_dept_with_gender(self) -> None:
        members = [dict(p, gender={"1": "男", "2": "女"}[p["gender"]])
                   for p in PEOPLE]
        with patch.object(dt, "_resolve_dept_target",
                          AsyncMock(return_value=("d1", "运维组"))), \
                patch.object(dt, "_dept_info",
                             AsyncMock(return_value={"count": len(members)})), \
                patch.object(dt, "_collect_dept_members",
                             AsyncMock(return_value={"direct": members,
                                                     "all": members,
                                                     "children": []})):
            out = asyncio.run(dt._search_dept_members("运维组", "女"))
        self.assertIn("「女」成员", out)
        self.assertIn("吴亮", out)
        self.assertNotIn("曾伟诚", out)

    def test_dept_all_male_is_honest(self) -> None:
        male = [dict(PEOPLE[0], gender="男")]
        with patch.object(dt, "_resolve_dept_target",
                          AsyncMock(return_value=("d1", "运维组"))), \
                patch.object(dt, "_dept_info",
                             AsyncMock(return_value={"count": len(male)})), \
                patch.object(dt, "_collect_dept_members",
                             AsyncMock(return_value={"direct": male, "all": male,
                                                     "children": []})):
            out = asyncio.run(dt._search_dept_members("运维组", "女"))
        self.assertIn("没有登记为「女」", out)


class TestReplyPassesGender(unittest.TestCase):
    """gender 必须真的传到查询函数，不能停在意图槽位里。"""

    def test_ancestor_lookup_receives_gender(self) -> None:
        calls: list[tuple[str, str]] = []

        async def fake_find(dept, role, gender=""):
            calls.append((dept, gender))
            if dept.endswith("前端组"):
                return {"members": [], "dept_name": dept}
            if dept == "创通易购-数据信息中心":
                return {"members": [
                    {"name": "吴亮", "title": "实施运维工程师"},
                    {"name": "Jane（程伊苗）", "title": "实施运维工程师"},
                ], "dept_name": dept}
            return {"members": [], "dept_name": dept}

        async def fake_search(args, ctx):
            if args.get("dept", "").endswith("前端组"):
                return "查到「前端组」...\n- 张三 | 职位: 前端开发工程师"
            return "没有找到"

        with patch.object(reply_bot, "_find_role_members_in_dept", fake_find), \
                patch.object(reply_bot, "_tool_search_contact", fake_search):
            out = asyncio.run(reply_bot.maybe_answer_role_question(
                "c1", "我们部门的女运维有那几个", "邹京龙", None, "u1",
                {"role": "运维", "gender": "女", "dept": "前端组"}))

        text = str(out)
        self.assertIn("2 位", text)
        self.assertIn("吴亮", text)
        self.assertNotIn("曾伟诚", text)
        self.assertTrue(all(g == "女" for _, g in calls), calls)

    def test_no_dept_branch_passes_gender(self) -> None:
        captured: dict = {}

        async def fake_search(args, ctx):
            captured.update(args)
            return "查到 2 位职位为「运维」的人员（仅公开字段）：\n- 吴亮 | 职位: 运维"

        with patch.object(reply_bot, "_tool_search_contact", fake_search):
            asyncio.run(reply_bot.maybe_answer_role_question(
                "c1", "公司有几个女运维", "邹京龙", None, "u1",
                {"role": "运维", "gender": "女"}))

        self.assertEqual(captured.get("gender"), "女")


if __name__ == "__main__":
    unittest.main()
