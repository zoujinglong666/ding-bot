# -*- coding: utf-8 -*-
"""禅道任务联动单测：列表解析 / 快照 diff / 格式化（纯逻辑，合成数据）"""
import os
import sys
import unittest
from unittest.mock import patch, AsyncMock

from app.tools import zentao_tools

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app.runtime import reply_bot  # noqa: E402

_MY_TASK_HTML = """
<html><body><div id="main"><table><tbody>
<tr><td>101</td><td><a href="/task-view-101.html">库存模块接口联调</a></td>
    <td>ERP项目</td><td>进行中</td><td>2026-12-20</td></tr>
<tr><td>102</td><td><a href="/task-view-102.html">登录页样式修复</a></td>
    <td>ERP项目</td><td>已完成</td><td></td></tr>
<tr><td>甲</td><td>非数据行忽略</td><td>x</td><td>x</td><td>x</td></tr>
</tbody></table></div></body></html>
"""

_MY_BUG_HTML = """
<html><body><div id="main"><table><tbody>
<tr><td>55</td><td><a href="/bug-view-55.html">下单页金额显示错误</a></td>
    <td>ERP</td><td>激活</td><td>2026-12-18</td></tr>
<tr><td>56</td><td><a href="/bug-view-56.html">列表分页重复</a></td>
    <td>ERP</td><td>已解决</td><td></td></tr>
</tbody></table></div></body></html>
"""


class ZentaoTaskTest(unittest.TestCase):
    def test_parse_list_page(self):
        tasks = zentao_tools.parse_list_page(_MY_TASK_HTML, "task")
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]["id"], "101")
        self.assertEqual(tasks[0]["title"], "库存模块接口联调")
        self.assertEqual(tasks[0]["status"], "进行中")
        self.assertEqual(tasks[0]["deadline"], "2026-12-20")
        bugs = zentao_tools.parse_list_page(_MY_BUG_HTML, "bug")
        self.assertEqual(len(bugs), 2)
        self.assertEqual(bugs[0]["status"], "激活")

    def test_parse_link_absolute_with_base(self):
        """传站点根地址时，相对 href 拼成可点击的绝对链接。"""
        bugs = zentao_tools.parse_list_page(
            _MY_BUG_HTML, "bug", "https://zentao.dev.ctonetech.net")
        self.assertEqual(bugs[0]["link"],
                         "https://zentao.dev.ctonetech.net/bug-view-55.html")
        self.assertEqual(bugs[1]["link"],
                         "https://zentao.dev.ctonetech.net/bug-view-56.html")

    def test_format_with_links_is_markdown(self):
        """有链接时输出 [标题](链接) markdown，点击跳详情。"""
        bugs = zentao_tools.parse_list_page(
            _MY_BUG_HTML, "bug", "https://zentao.dev.ctonetech.net")
        out = zentao_tools.format_my_lists({"tasks": [], "bugs": bugs})
        self.assertIn("[#55 下单页金额显示错误](https://zentao.dev.ctonetech.net/bug-view-55.html)",
                      out)
        self.assertIn("（激活，截止 2026-12-18）", out)

    def test_parse_empty_page(self):
        self.assertEqual(zentao_tools.parse_list_page("<html></html>", "task"), [])

    def test_diff_snapshot_new_and_status(self):
        old = {"task-101": "未开始｜库存模块接口联调"}
        new = {
            "task-101": "进行中｜库存模块接口联调",
            "task-102": "已完成｜登录页样式修复",
        }
        changes = zentao_tools.diff_snapshot(old, new)
        self.assertEqual(len(changes), 2)
        joined = "\n".join(changes)
        self.assertIn("状态：未开始 → 进行中", joined)
        self.assertIn("新增 TASK #102", joined)

    def test_diff_snapshot_removal_not_reported(self):
        old = {"task-101": "进行中｜x", "task-102": "已完成｜y"}
        new = {"task-101": "进行中｜x"}
        self.assertEqual(zentao_tools.diff_snapshot(old, new), [])

    def test_format_my_lists(self):
        lists = {"tasks": zentao_tools.parse_list_page(_MY_TASK_HTML, "task"),
                 "bugs": zentao_tools.parse_list_page(_MY_BUG_HTML, "bug")}
        out = zentao_tools.format_my_lists(lists, "张三")
        self.assertIn("张三的禅道任务（任务 2 项 / bug 2 个）", out)
        self.assertIn("#101 库存模块接口联调（进行中，截止 2026-12-20）", out)
        self.assertIn("#55 下单页金额显示错误（激活，截止 2026-12-18）", out)

    def test_format_empty(self):
        out = zentao_tools.format_my_lists({"tasks": [], "bugs": []})
        self.assertIn("没有分配", out)

    def test_credential_map(self):
        with patch.dict(os.environ, {
                "ZENTAO_USER_MAP": '{"张三": "zs:pw1", "李四": {"account": "li", "password": "pw2"}}'}):
            self.assertEqual(zentao_tools._credential_for("张三"), ("zs", "pw1"))
            self.assertEqual(zentao_tools._credential_for("李四"), ("li", "pw2"))
            self.assertIsNone(zentao_tools._credential_for("王五"))

    def test_handler_trigger_gate(self):
        # 非禅道消息不接
        self._run_handler("今天天气怎么样", called=False)
        # 禅道 + 任务 + 我的 → 接
        self._run_handler("我的禅道任务", called=True)
        self._run_handler("查询张三的禅道任务", called=True)
        # 评论/知识问法不能被「禅道+bug+哪些」关键词抢答
        self._run_handler("禅道有哪些 bug 比较严重", called=False)
        self._run_handler("禅道 bug 管理有什么问题", called=False)
        # 带 bug 链接 → 交给 zentao_flow，不接
        self._run_handler("https://zentao.dev.ctonetech.net/bug-view-55.html 帮我看看",
                          called=False)

    def _run_handler(self, question: str, called: bool):
        with patch.object(reply_bot, "compose_turn", new=AsyncMock(return_value=None)) as ct, \
                patch.object(reply_bot, "send_reply", AsyncMock(return_value=True)), \
                patch.object(zentao_tools, "fetch_my_lists",
                             AsyncMock(return_value={"tasks": [], "bugs": []})):
            out = _drive(reply_bot.maybe_handle_zentao_task_command(
                "c", "张三", "u", question, True, True))
            self.assertEqual(ct.await_count > 0, called, msg=question)
            if called:
                self.assertIn("禅道", str(ct.await_args))


def _drive(coro):
    import asyncio
    return asyncio.run(coro)


if __name__ == "__main__":
    unittest.main()
