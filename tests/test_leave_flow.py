# -*- coding: utf-8 -*-
"""回归：请假「一句话 → 方案 → 一次确认」与图片控件。

线上痛点（2026-12-08 反馈）：
- 一句话请假后要来回问好几遍，每问一次整条 dws 链路从零重跑；
- 入职日期/职务代理人每单都重新问；
- 病假条图片永远传不进审批单（旧实现遇到 DDPhotoField 直接判「不支持」）。

这些用例锁住三件事：
1. 中文口语能稳定解析成类型/时间/半天；
2. 确认时不再重算（只调 create-instance + 回读），缺字段只问一次；
3. 图片能上传进 DDPhotoField。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.flows import leave_flow  # noqa: E402
from app.tools import media_registry  # noqa: E402
from app.tools import office_tools  # noqa: E402


class TestParseLeave(unittest.TestCase):
    def test_one_sentence_full_slots(self) -> None:
        now = datetime(2026, 12, 8, 10, 0)
        got = leave_flow.parse_leave_request("明天上午请半天病假，要去医院复查", now)
        self.assertEqual(got["leave_type"], "病假")
        self.assertEqual(got["start"], "2026-12-09 09:00")
        self.assertEqual(got["end"], "2026-12-09 12:00")
        self.assertTrue(got["half_day"])
        self.assertEqual(got["period"], "上午")
        self.assertEqual(got["reason"], "要去医院复查")

    def test_relative_date_and_duration(self) -> None:
        now = datetime(2026, 12, 8, 10, 0)
        got = leave_flow.parse_leave_request("9号到10号请两天年假", now)
        self.assertEqual(got["leave_type"], "年假")
        self.assertEqual(got["start_date"], "2026-12-09")
        self.assertEqual(got["end_date"], "2026-12-10")

    def test_no_date_does_not_guess(self) -> None:
        got = leave_flow.parse_leave_request("帮我请个假", datetime(2026, 12, 8, 10, 0))
        self.assertEqual(got["start"], "")
        self.assertEqual(got["leave_type"], "")

    def test_policy_questions_are_not_requests(self) -> None:
        for text in ("请假流程是什么", "年假有几天", "今天谁请假了",
                     "明天请假可以吗", "提醒我明天请假", "我刚提交了请假",
                     "我要请假流程", "明天请假需要什么材料"):
            self.assertFalse(leave_flow.is_leave_request(text), text)

    def test_real_requests_detected(self) -> None:
        for text in ("我明天请一天病假", "帮我请个假", "下周一调休",
                     "明天下午请病假"):
            self.assertTrue(leave_flow.is_leave_request(text), text)

    def test_confirm_and_cancel(self) -> None:
        self.assertTrue(leave_flow.detect_confirm("确认提交请假"))
        self.assertTrue(leave_flow.detect_confirm("确认"))
        self.assertFalse(leave_flow.detect_confirm("明天"))
        self.assertTrue(leave_flow.detect_cancel("算了吧"))
        self.assertFalse(leave_flow.detect_cancel("明天"))

    def test_has_date(self) -> None:
        for text in ("明天", "2026-12-09", "9号", "下周一", "12月9日"):
            self.assertTrue(leave_flow.has_date(text), text)
        for text in ("改成下午", "病假", "帮我请个假"):
            self.assertFalse(leave_flow.has_date(text), text)

    def test_supplement_hire_date_and_agent(self) -> None:
        got = leave_flow.parse_leave_supplement("入职日期 2020-03-01", need_hire=True)
        self.assertEqual(got["hire_date"], "2020-03-01")
        self.assertEqual(got["rest"], "")
        got = leave_flow.parse_leave_supplement("代理人：陈潘", need_agent=True)
        self.assertEqual(got["agent"], "陈潘")
        self.assertEqual(got["rest"], "")
        # 只在等代理人时才把「单独一个名字」当代理人
        self.assertEqual(leave_flow.parse_leave_supplement("陈潘")["agent"], "")
        self.assertEqual(
            leave_flow.parse_leave_supplement("陈潘", need_agent=True)["agent"], "陈潘")

    def test_supplement_does_not_swallow_dates_or_types(self) -> None:
        for text in ("明天", "改成后天下午", "病假", "确认提交请假", "算了吧"):
            got = leave_flow.parse_leave_supplement(
                text, need_hire=True, need_agent=True)
            self.assertEqual(got["hire_date"], "", text)
            self.assertEqual(got["agent"], "", text)

    def test_supplement_mixed_with_leave_request(self) -> None:
        got = leave_flow.parse_leave_supplement(
            "2020年3月1日入职，明天请病假", need_hire=True)
        self.assertEqual(got["hire_date"], "2020-03-01")
        self.assertEqual(got["rest"], "")


# ---------- 受控的钉钉侧：只关心命令与请求内容，不真的发请求 ----------

LEAVE_ITEMS = [
    {"componentName": "DepartmentField",
     "props": {"label": "部门", "required": True}},
    {"componentName": "TextField",
     "props": {"label": "申请人职位", "required": True}},
    {"componentName": "DDHolidayField",
     "props": {"id": "holiday", "label": ["开始时间", "结束时间"],
               "options": [
                   {"name": "病假", "unit": "hour", "leaveCode": "code-sick"},
                   {"name": "事假", "unit": "hour", "leaveCode": "code-personal"},
                   {"name": "年假", "unit": "halfDay", "leaveCode": "code-annual"},
               ]}},
    {"componentName": "DDDateField",
     "props": {"label": "入职日期", "required": True}},
    {"componentName": "InnerContactField",
     "props": {"label": "职务代理人", "required": True}},
    {"componentName": "TextareaField",
     "props": {"label": "请假事由", "required": True}},
    {"componentName": "DDPhotoField",
     "props": {"label": "图片", "required": None}},
]


class FakeDws:
    """按命令前缀返回固定 JSON，并记录每次请求。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.requests: list[str] = []

    async def json(self, args, timeout=60):
        self.calls.append(list(args))
        cmd = " ".join(args)
        if "get-approve-template" in cmd:
            return {"data": {"templates": [
                {"processCode": "PROC-1", "formName": "HR-001休假申请流程"}]}}
        if "form-schema" in cmd:
            content = json.dumps({"items": LEAVE_ITEMS}, ensure_ascii=False)
            return {"result": {"content": content}}
        if "leave-duration" in cmd:
            return {"durationInDay": 1, "durationInHour": 8, "corpId": "corp-1"}
        if "leave-check" in cmd:
            return {"success": True}
        if "get-self" in cmd:
            return {"result": [{"orgEmployeeModel": {
                "orgUserName": "赖福彬",
                "depts": [{"deptId": 123}]}}]}
        if "image" in cmd and "upload" in cmd:
            return {"ok": True, "data": {"mediaIdV2": "MID-1"}}
        if "forecast-process" in cmd:
            self.requests.append(args[args.index("--request") + 1])
            return {"success": True, "result": {
                "forecastSuccess": True,
                "workflowActivityRuleVOs": [
                    {"activityName": "发起人"}, {"activityName": "主管审批"}]}}
        return {}

    async def raw(self, args, timeout=60):
        self.calls.append(list(args))
        return '{"success":true,"result":{"processInstanceId":"INST-1"}}'

    def count(self, needle: str) -> int:
        return sum(1 for c in self.calls if needle in " ".join(c))


class TestSubmitLeaveFlow(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="leave_test_")
        self._old_defaults = leave_flow._DEFAULTS_FILE
        leave_flow._DEFAULTS_FILE = os.path.join(self.tmp, "defaults.json")
        leave_flow._DEFAULTS = None
        leave_flow._DRAFTS.clear()
        media_registry.clear()
        office_tools._LEAVE_FORM_CACHE = None
        office_tools._SELF_INFO_CACHE.clear()
        self.dws = FakeDws()
        self.ctx = {"chat_id": "cid-1", "sender": "赖福彬",
                    "sender_id": "u-1", "question": "我明天请一天病假"}

    def tearDown(self) -> None:
        leave_flow._DEFAULTS_FILE = self._old_defaults
        leave_flow._DEFAULTS = None
        leave_flow._DRAFTS.clear()
        media_registry.clear()
        office_tools._LEAVE_FORM_CACHE = None
        office_tools._SELF_INFO_CACHE.clear()

    def _run(self, args: dict) -> str:
        async def fake_lookup(name, deadline=None):
            return {"orgTitle": "前端开发", "orgUserId": "agent-9"} if name == "王五" else {
                "orgTitle": "前端开发"}

        async def fake_detail(_args, _ctx):
            return "审批状态：审批中"

        with mock.patch.object(office_tools, "run_dws_json", self.dws.json), \
                mock.patch.object(office_tools, "run_dws", self.dws.raw), \
                mock.patch.object(office_tools, "_lookup_profile_by_name", fake_lookup), \
                mock.patch.object(office_tools, "_tool_approval_detail", fake_detail):
            import asyncio
            return asyncio.run(office_tools._tool_submit_leave(dict(args), dict(self.ctx)))

    def test_preview_then_confirm_skips_recompute(self) -> None:
        # 首次：给方案（问入职日期，因为档案接口拿不到）
        preview = self._run({"leave_type": "病假", "start": "2026-12-09",
                             "hire_date": "2020-03-01", "agent": "王五"})
        self.assertIn("请假方案", preview)
        self.assertIn("回复「确认提交请假」", preview)
        forecast_before = self.dws.count("forecast-process")
        self.assertEqual(forecast_before, 1)
        self.assertEqual(self.dws.count("leave-duration"), 1)
        self.assertEqual(self.dws.count("create-instance"), 0)

        # 确认：不再算时长/校验/预演，只提交 + 回读
        done = self._run({"confirm": 1, "start": "2026-12-09"})
        self.assertIn("已提交请假审批", done)
        self.assertIn("INST-1", done)
        self.assertEqual(self.dws.count("leave-duration"), 1)
        self.assertEqual(self.dws.count("leave-check"), 1)
        self.assertEqual(self.dws.count("forecast-process"), 1)
        self.assertEqual(self.dws.count("create-instance"), 1)
        # 模板/表单结构只查一次（缓存命中）
        self.assertEqual(self.dws.count("get-approve-template"), 1)
        self.assertEqual(self.dws.count("form-schema"), 1)

    def test_missing_hire_date_asks_once_then_remembers(self) -> None:
        ask = self._run({"leave_type": "病假", "start": "2026-12-09", "agent": "王五"})
        self.assertIn("入职日期", ask)
        self.assertIn("还差：", ask)
        # 补一句入职日期即可继续，不会重问类型/时间/代理人
        preview = self._run({"hire_date": "2021-07-01"})
        self.assertIn("请假方案", preview)
        self.assertNotIn("还差：", preview)
        # 下一单不再问入职日期
        leave_flow._DRAFTS.clear()
        again = self._run({"leave_type": "事假", "start": "2026-12-10"})
        self.assertNotIn("入职日期", again)

    def test_image_uploaded_into_photo_field(self) -> None:
        img = os.path.join(self.tmp, "sick.jpg")
        with open(img, "wb") as fh:
            fh.write(b"\xff\xd8\xff\xe0" + b"0" * 200)
        media_registry.register("cid-1", img, "u-1", "赖福彬")

        preview = self._run({"leave_type": "病假", "start": "2026-12-09",
                             "hire_date": "2020-03-01", "agent": "王五"})
        self.assertIn("图片：已附 1 张", preview)
        self.assertEqual(self.dws.count("image"), 1)
        request = json.loads(self.dws.requests[-1])
        values = {e["name"]: e["value"] for e in request["formComponentValues"]}
        self.assertEqual(json.loads(values["图片"]), ["MID-1"])

    def test_photo_optional_when_no_image(self) -> None:
        preview = self._run({"leave_type": "事假", "start": "2026-12-09",
                             "hire_date": "2020-03-01", "agent": "王五"})
        self.assertIn("请假方案", preview)
        self.assertNotIn("还差：", preview)
        self.assertNotIn("图片", preview)

    def test_half_day_then_full_day(self) -> None:
        self.ctx["question"] = "明天上午请半天病假"
        first = self._run({"leave_type": "病假", "hire_date": "2020-03-01", "agent": "王五"})
        self.assertIn("09:00 → ", first)
        self.assertIn("12:00", first)
        self.ctx["question"] = "改成全天"
        second = self._run({})
        self.assertIn("18:30", second)
        self.assertNotIn("12:00", second)

    def test_switch_to_afternoon_keeps_date(self) -> None:
        self.ctx["question"] = "明天上午请半天病假"
        first = self._run({"leave_type": "病假", "hire_date": "2020-03-01", "agent": "王五"})
        day = first.split("时间：")[1][:10]
        self.ctx["question"] = "改成下午"
        out = self._run({})
        self.assertIn(f"{day} 14:00", out)
        self.assertIn("18:30", out)

    def test_supplement_hire_date_does_not_move_leave_date(self) -> None:
        self.ctx["question"] = "我明天请一天病假"
        ask = self._run({"leave_type": "病假"})
        self.assertIn("还差：", ask)
        # 补入职日期时，那个日期不能被当成请假开始时间
        self.ctx["question"] = "入职日期2020-03-01，代理人王五"
        preview = self._run({"hire_date": "2020-03-01", "agent": "王五"})
        # 日期必须按运行当天算：写死 2026-12-09 的用例过一天就变成假失败
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertIn(f"{tomorrow} 09:00 → {tomorrow} 18:30", preview)
        self.assertNotIn("2020-03-01 09:00", preview)
        self.assertNotIn("事由：入职日期", preview)

    def test_confirm_keeps_end_time_and_reason(self) -> None:
        self.ctx["question"] = "我明天请一天病假，要去医院复查"
        preview = self._run({"leave_type": "病假", "hire_date": "2020-03-01",
                             "agent": "王五"})
        self.assertIn("事由：要去医院复查", preview)
        start = leave_flow.load_draft(
            leave_flow.draft_key("cid-1", "u-1", "赖福彬"))["start"]
        # 确认句本身不是事由，也不能把结束时间改成开始时间（否则时长 0）
        self.ctx["question"] = "确认提交请假"
        done = self._run({"confirm": 1, "start": start})
        self.assertIn("已提交请假审批", done)
        self.assertIn("09:00 → ", done)
        self.assertIn("18:30", done)
        self.assertNotIn("事由：确认", done)
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertNotIn(f"{tomorrow} 09:00 → {tomorrow} 09:00", done)

    def test_cancel_drops_draft(self) -> None:
        self._run({"leave_type": "病假", "start": "2026-12-09",
                   "hire_date": "2020-03-01", "agent": "王五"})
        key = leave_flow.draft_key("cid-1", "u-1", "赖福彬")
        self.assertTrue(leave_flow.load_draft(key))
        msg = self._run({"cancel": 1})
        self.assertIn("取消", msg)
        self.assertFalse(leave_flow.load_draft(key))


if __name__ == "__main__":
    unittest.main()
