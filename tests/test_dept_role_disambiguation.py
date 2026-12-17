# -*- coding: utf-8 -*-
"""部门 / 岗位歧义回归。

线上反馈（2026-12-08）：用户问「我们部门的运维有那几个」，
机器人回「前端组里职位为「运维」的 0 位成员」，而正确答案是
「数据信息中心-运维组」有 3 人（Jane / 曾伟诚 / 吴亮）。

三个根因：
1. 口语里「哪」被打成「那」，所有岗位规则一条都不命中；
2. 「我们部门」被无条件当成代词替换成提问者部门，连「我们部门的运维组」也被覆盖；
3. 「运维」既可能是职位也可能是部门名，职位查空后没有再按部门试一次。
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

from app.intent import agent_intent  # noqa: E402
from app.runtime import reply_bot  # noqa: E402


class TestTypoNaIsEquivalentToNa(unittest.TestCase):
    """「有那几个」与「有哪几个」必须等价，否则整句规则全落空。"""

    def test_role_count_with_typo(self) -> None:
        self.assertEqual(agent_intent._extract_role_count_query("我们公司有几个女运维"),
                         ("运维", "女"))
        self.assertEqual(agent_intent._extract_role_count_query("我们部门有几个运维"),
                         ("运维", ""))

    def test_role_post_query_with_typo(self) -> None:
        self.assertEqual(agent_intent._extract_role_query("产品经理有那几个"), "产品经理")
        self.assertEqual(agent_intent._extract_role_query("产品经理有哪几个"), "产品经理")

    def test_dept_members_with_typo(self) -> None:
        self.assertEqual(agent_intent._extract_dept_query("运维组有那几个"), "运维组")
        self.assertEqual(agent_intent._extract_dept_query("运维组有哪几个"), "运维组")


class TestDeptVersusRole(unittest.TestCase):
    """「部门 + X + 有哪几个」问的是子部门，不是岗位人数。"""

    def test_self_dept_sub_department_query(self) -> None:
        for q in ("我们部门的运维有那几个", "我们部门的运维有哪几个",
                  "本部门的运维有那几位"):
            self.assertEqual(agent_intent._extract_dept_query(q), "运维", q)
            self.assertEqual(agent_intent._extract_role_query(q), "", q)
            self.assertEqual(agent_intent._extract_role_count_query(q), ("", ""), q)

    def test_count_before_role_stays_role_query(self) -> None:
        # 语序相反时不改判：这是问岗位人数
        q = "我们部门有几个运维"
        self.assertEqual(agent_intent._extract_dept_query(q), "")
        self.assertEqual(agent_intent._extract_role_query(q), "运维")

    def test_clean_role_name_strips_dept_attribute_only(self) -> None:
        self.assertEqual(agent_intent._clean_role_name("部门的运维"), "运维")
        self.assertEqual(agent_intent._clean_role_name("我们部门的运维"), "运维")
        # 不误伤真实岗位名
        self.assertEqual(agent_intent._clean_role_name("部门经理"), "部门经理")


class TestSelfDeptPronounIsScoped(unittest.TestCase):
    """具体部门名不能被「我们部门」覆盖成提问者部门。"""

    def _call(self, dept: str, question: str):
        with patch.object(reply_bot, "_asker_dept", AsyncMock(return_value="前端组")) as asker, \
                patch.object(reply_bot, "_tool_search_contact",
                             AsyncMock(return_value="查到「运维组」...\n- 吴亮 | 职位: 运维")) as search:
            out = asyncio.run(reply_bot.maybe_answer_dept_members(
                "c1", question, "邹京龙", None, "u1", {"dept": dept}))
        return out, asker, search

    def test_concrete_dept_is_not_replaced(self) -> None:
        out, asker, search = self._call("运维组", "我们部门的运维组有哪几个")
        asker.assert_not_awaited()
        search.assert_awaited()
        self.assertIn("运维组", str(out))

    def test_pronoun_is_still_resolved(self) -> None:
        out, asker, search = self._call("我们部门", "我们部门有哪几个")
        asker.assert_awaited()
        # 代词被解析成提问者部门后再去查，而不是拿「我们部门」直接搜
        self.assertEqual(search.await_args.args[0]["dept"], "前端组")


class TestRoleFallbackToDept(unittest.TestCase):
    """职位查空后按部门再试，避免漏掉同名的真实部门。"""

    def test_zero_role_members_falls_back_to_dept(self) -> None:
        async def fake_search(args, ctx):
            if args.get("dept") == "前端组":
                return "查到「前端组」...\n- 张三 | 职位: 前端开发工程师"
            if args.get("dept") == "运维":
                return "查到「运维组」（deptId: 123）...\n- Jane（程伊苗） | 职位: 运维\n- 吴亮 | 职位: 运维"
            return "没有找到"

        with patch.object(reply_bot, "_tool_search_contact", fake_search), \
                patch.object(reply_bot, "_find_role_members_in_dept",
                             AsyncMock(return_value={"members": [],
                                                     "dept_name": "前端组"})):
            out = asyncio.run(reply_bot.maybe_answer_role_question(
                "c1", "我们部门的运维有那几个", "邹京龙", None, "u1",
                {"role": "运维", "dept": "前端组"}))

        self.assertIn("运维组", str(out))
        self.assertIn("吴亮", str(out))
        self.assertNotIn("没有这个职位的人员", str(out))


class TestAncestorFallback(unittest.TestCase):
    """本级查空后沿部门路径向上逐级查（前端组 → 开发组 → 数据信息中心）。"""

    def test_ancestor_paths_order(self) -> None:
        chain = reply_bot._dept_ancestor_paths(
            "创通易购-数据信息中心-开发组-前端组")
        self.assertEqual(chain, ["创通易购-数据信息中心-开发组-前端组",
                                 "创通易购-数据信息中心-开发组",
                                 "创通易购-数据信息中心",
                                 "创通易购"])

    def test_zero_in_leaf_walks_up_to_parent(self) -> None:
        full_path = "创通易购-数据信息中心-开发组-前端组"

        async def fake_role_in_dept(dept, role, gender=""):
            if dept == full_path:
                return {"members": [], "dept_name": full_path}
            if dept == "创通易购-数据信息中心-开发组":
                return {"members": [], "dept_name": dept}
            if dept == "创通易购-数据信息中心":
                return {"members": [
                    {"name": "Jane（程伊苗）", "title": "运维"},
                    {"name": "曾伟诚", "title": "运维"},
                    {"name": "吴亮（吴亮）", "title": "运维"},
                ], "dept_name": dept}
            return {"members": [], "dept_name": dept}

        async def fake_search(args, ctx):
            if args.get("dept") == full_path:
                return f"查到「{full_path}」...\n- 张三 | 职位: 前端开发工程师"
            return "没有找到"

        with patch.object(reply_bot, "_find_role_members_in_dept", fake_role_in_dept), \
                patch.object(reply_bot, "_tool_search_contact", fake_search):
            out = asyncio.run(reply_bot.maybe_answer_role_question(
                "c1", "我们部门的运维有那几个", "邹京龙", None, "u1",
                {"role": "运维", "dept": "前端组"}))

        text = str(out)
        self.assertIn("创通易购-数据信息中心", text)
        self.assertIn("Jane", text)
        self.assertIn("3 位", text)
        self.assertNotIn("没有这个职位的人员", text)

    def test_no_ancestor_hit_keeps_honest_message(self) -> None:
        async def fake_role_in_dept(dept, role, gender=""):
            return {"members": [], "dept_name": dept}

        async def fake_search(args, ctx):
            return "没有找到"

        with patch.object(reply_bot, "_find_role_members_in_dept", fake_role_in_dept), \
                patch.object(reply_bot, "_tool_search_contact", fake_search), \
                patch.object(reply_bot, "_resolve_dept_target",
                             AsyncMock(return_value="没有找到「前端组」相关的部门")):
            out = asyncio.run(reply_bot.maybe_answer_role_question(
                "c1", "我们部门的运维有那几个", "邹京龙", None, "u1",
                {"role": "运维", "dept": "前端组"}))

        text = str(out)
        self.assertIn("没有", text)
        self.assertNotIn("Jane", text)


class TestSubQuestionGuard(unittest.TestCase):
    """子问题不得凭空加入原文没有的筛选词。"""

    def test_invented_gender_is_dropped(self) -> None:
        q = "我们部门的运维有那几个"
        subs = agent_intent._normalize_sub_questions(
            [{"text": "我们部门有哪些女运维", "answer_type": "count"}], q)
        self.assertTrue(subs)
        self.assertFalse(any("女" in s["text"] for s in subs), subs)

    def test_gender_in_original_is_kept(self) -> None:
        q = "我们公司有几个女运维"
        subs = agent_intent._normalize_sub_questions(
            [{"text": "公司有哪些女运维", "answer_type": "count"}], q)
        self.assertTrue(any("女" in s["text"] for s in subs), subs)


if __name__ == "__main__":
    unittest.main()
