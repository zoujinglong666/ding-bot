# -*- coding: utf-8 -*-
"""2026-12-08 修复：create-instance 只回 errorMsg=ok 时不得误报失败。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import office_tools as ot  # noqa: E402

ARGS = {"leave_type": "调休", "start": "2026-12-09 09:00",
        "end": "2026-12-09 18:30", "reason": "家里有事",
        "agent": "赖福彬", "hire_date": "2024-03-18"}
SUMMARY = "请假方案（HR-001休假申请流程）"


class TestLeaveSubmitResult(unittest.TestCase):
    def test_error_msg_ok_without_instance_is_success(self) -> None:
        now_ms = int(time.time() * 1000)
        listed = {"result": {"values": [{
            "processInstanceId": "INST-OK-1",
            "processCreateTime": str(now_ms),
            "formMassage": "请假类型:调休<br>开始时间:2026-12-09 09:00<br>"
                           "结束时间:2026-12-09 18:30",
            "title": "Carter（邹京龙）提交的HR-001休假申请流程",
            "status": "RUNNING",
        }]}}
        with patch.object(ot, "run_dws", AsyncMock(return_value='{"errorMsg":"ok"}')), \
             patch.object(ot, "run_dws_json", AsyncMock(return_value=listed)), \
             patch.object(ot, "_tool_approval_detail", AsyncMock(return_value="审批详情")), \
             patch("app.flows.leave_flow.drop_draft"), \
             patch("app.tools.media_registry.take"):
            out = asyncio.run(ot._leave_submit_request(
                {}, SUMMARY, "HR-001休假申请流程", ARGS,
                {"chat_id": "c", "sender": "邹京龙", "sender_id": "oid"}, "key"))
        self.assertIn("已提交请假审批", out)
        self.assertIn("INST-OK-1", out)
        self.assertNotIn("发起失败", out)

    def test_success_without_findable_instance_still_not_failure(self) -> None:
        with patch.object(ot, "run_dws", AsyncMock(return_value='{"errorMsg":"ok"}')), \
             patch.object(ot, "run_dws_json", AsyncMock(return_value={})), \
             patch("app.flows.leave_flow.drop_draft"), \
             patch("app.tools.media_registry.take"):
            out = asyncio.run(ot._leave_submit_request(
                {}, SUMMARY, "HR-001", ARGS, {"chat_id": "c"}, "key"))
        self.assertIn("已提交请假审批", out)
        self.assertIn("未回传实例号", out)

    def test_real_error_still_fails(self) -> None:
        with patch.object(ot, "run_dws",
                          AsyncMock(return_value='{"error":{"message":"表单字段不合法"}}')):
            out = asyncio.run(ot._leave_submit_request(
                {}, SUMMARY, "HR-001", ARGS, {"chat_id": "c"}, "key"))
        self.assertIn("请假发起失败", out)
        self.assertIn("表单字段不合法", out)


if __name__ == "__main__":
    unittest.main()
