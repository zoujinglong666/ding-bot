# -*- coding: utf-8 -*-
"""回归：请假「职务代理人」入参归一化。

2026-12-08 10:35 线上 badcase（agent_logs.sqlite）：
- 工具成功时的代理人是「邹京龙」，但外发消息按称呼替换成「主人」；
- 用户回「确认提交请假」后，模型从上下文抄了 agent=主人，
  submit_leave 去通讯录查「主人」→ 请假发起失败：找不到职务代理人「主人」；
- 用户补「职务代理人：赖福彬」时，模型写成 agent_override，工具只认 agent，
  纠正被忽略，仍拿「主人」去查，再次失败。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools.office_tools import _normalize_leave_agent  # noqa: E402


class TestLeaveAgent(unittest.TestCase):
    def test_override_wins_over_display_alias(self) -> None:
        got = _normalize_leave_agent(
            {"agent": "主人", "agent_override": "赖福彬"}, {"sender": "邹京龙"})
        self.assertEqual(got, "赖福彬")

    def test_alias_does_not_fall_back_to_applicant(self) -> None:
        got = _normalize_leave_agent({"agent": "主人"}, {"sender": "邹京龙"})
        self.assertEqual(got, "")

    def test_real_name_kept(self) -> None:
        got = _normalize_leave_agent({"agent": "赖福彬"}, {"sender": "邹京龙"})
        self.assertEqual(got, "赖福彬")

    def test_missing_agent_does_not_use_sender(self) -> None:
        got = _normalize_leave_agent({}, {"sender": "邹京龙"})
        self.assertEqual(got, "")

    def test_applicant_cannot_be_own_agent(self) -> None:
        got = _normalize_leave_agent(
            {"agent": "赖福彬"}, {"sender": "Felix（赖福彬）"})
        self.assertEqual(got, "")

    def test_alias_sender_not_used_as_name(self) -> None:
        # 连申请人都是「主人」这种称呼时不能当真人名，交给缺失校验去追问
        got = _normalize_leave_agent({"agent": "主人"}, {"sender": "主人"})
        self.assertEqual(got, "")

    def test_proxy_alias_key(self) -> None:
        got = _normalize_leave_agent({"proxy": "陈潘"}, {"sender": "邹京龙"})
        self.assertEqual(got, "陈潘")


if __name__ == "__main__":
    unittest.main()
