# -*- coding: utf-8 -*-
"""回归：「我们部门」类代词在 dept_members 分支必须先解析成真实部门。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402

REAL_DEPT = "创通易购-数据信息中心-开发组-前端组"


class TestDeptSelf(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_self_dept_resolved_before_contact_search(self) -> None:
        search = AsyncMock(return_value=f"{REAL_DEPT}共 4 位成员：Felix、Carter、Cole、Soren")
        with patch.object(reply_bot, "_asker_dept", new_callable=AsyncMock,
                          return_value=REAL_DEPT), \
                patch.object(reply_bot, "_tool_search_contact", new=search):
            out = self.run_async(reply_bot.maybe_answer_dept_members(
                "cid", "Carter", "我们部门的层级分组是什么样的",
                None, "oid", {"dept": "我们部门", "answer_shape": "list"}))
        self.assertIsNotNone(out)
        self.assertEqual(search.await_args.args[0], {"dept": REAL_DEPT})
        self.assertNotIn("没有找到", out)

    def test_self_dept_unresolved_returns_none(self) -> None:
        with patch.object(reply_bot, "_asker_dept", new_callable=AsyncMock,
                          return_value=""), \
                patch.object(reply_bot, "_tool_search_contact",
                             new_callable=AsyncMock) as search:
            out = self.run_async(reply_bot.maybe_answer_dept_members(
                "cid", "Carter", "我们部门有哪些人", None, "oid",
                {"dept": "我们部门"}))
        self.assertIsNone(out)
        search.assert_not_awaited()

    def test_asker_dept_extracts_from_profile(self) -> None:
        obs = (f"姓名：Carter（邹京龙）\n职位：前端工程师\n部门：{REAL_DEPT}\n"
               "直属主管：某某\n")
        with patch.object(reply_bot, "_tool_user_detail", new_callable=AsyncMock,
                          return_value=obs):
            out = self.run_async(reply_bot._asker_dept({}, 5.0))
        self.assertEqual(out, REAL_DEPT)

    def test_explicit_dept_skips_resolution(self) -> None:
        with patch.object(reply_bot, "_asker_dept", new_callable=AsyncMock) as asker, \
                patch.object(reply_bot, "_tool_search_contact",
                             new_callable=AsyncMock, return_value="行政部共 2 位成员"):
            self.run_async(reply_bot.maybe_answer_dept_members(
                "cid", "Carter", "行政部有哪些人", None, "oid",
                {"dept": "行政部"}))
        asker.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
