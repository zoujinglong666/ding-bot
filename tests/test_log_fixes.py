# -*- coding: utf-8 -*-
"""昨晚日志自查问题的回归测试：占位符下标、部门职位拆分、事实纠正。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb
import tool_evidence as te


def run(coro):
    return asyncio.run(coro)


def test_ref_with_array_index_resolves():
    # $1 = 上一步 list_group_members 的结果（成员列表），$1[0].name 取第一个成员
    artifacts = [[{"name": "邹京龙"}, {"name": "叶智强"}]]
    assert te._resolve_args({"keyword": "$1[0].name"}, artifacts) == {"keyword": "邹京龙"}
    assert te._resolve_args({"keyword": "$1[1].name"}, artifacts) == {"keyword": "叶智强"}
    # 兼容结果对象里带 items/rows 列表的写法
    assert te._resolve_args(
        {"keyword": "$1[0].name"}, [{"items": [{"name": "叶智强"}]}]) == {"keyword": "叶智强"}


def test_ref_with_array_index_counts_as_unresolved_when_missing():
    assert te._has_unresolved({"keyword": "$1[0].name"}) is True
    assert te._has_unresolved({"keyword": "$1.name"}) is True
    assert te._has_unresolved({"keyword": "plain"}) is False


def test_self_dept_hint_detection():
    assert rb._is_self_dept_hint("我们部门") is True
    assert rb._is_self_dept_hint("我的部门") is True
    assert rb._is_self_dept_hint("当前部门") is True
    assert rb._is_self_dept_hint("前端组") is False


def test_role_question_filters_by_self_dept(monkeypatch):
    """「我们部门的产品经理」只返回本部门成员，不再是全公司名单。"""
    sent = []

    async def fake_user_detail(args, ctx):
        return "- 姓名：Carter（邹京龙）\n职位：前端开发工程师\n部门：前端组\n工号：CT00572"

    async def fake_search_contact(args, ctx):
        assert "dept" in args and args["dept"] == "前端组"
        return ("查到「前端组」含子部门共 5 位成员（直属 4 位；子部门 1 位）（仅公开字段）：\n"
                "- Burce(黄尚勇) | 职位: 产品经理\n"
                "- Flora(付家华) | 职位: 产品经理\n"
                "- Mayanne(李美艳) | 职位: 高级产品经理\n"
                "- Soren(叶智强) | 职位: 前端负责人")

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "_tool_user_detail", fake_user_detail)
    monkeypatch.setattr(rb, "_tool_search_contact", fake_search_contact)
    monkeypatch.setattr(rb, "send_reply", fake_reply)

    answer = run(rb.maybe_answer_role_question(
        "g1", "邹京龙", "我们部门的产品经理分别叫什么名字",
        time.monotonic() + 60, "u1",
        slots={"role": "产品经理", "dept": "我们部门"}))

    assert answer is not None
    assert "3 位成员" in answer
    assert "前端负责人" not in answer
    assert "5 位成员" not in answer


def test_self_field_present_corrects_false_not_found():
    obs = [{"tool": "user_detail", "ok": True,
            "result": "姓名：Carter（邹京龙）\n部门：前端组\n工号：CT00572"}]
    answer = "主人，我查了，查不到。我是群里的 AI 助手，没有「主人」这个概念。"
    out = te._enforce_self_field_present(answer, obs, "你的主人所在的部门是什么")
    assert "查到了：你的部门是 前端组" in out
    assert "查不到" not in out


def test_no_false_capability_corrects_denial():
    answer = "赖福彬，饮食记录我这边没有专门的长期记忆功能可以帮你存。"
    out = te._enforce_no_false_capability(answer, "记一下，昨天我吃巴沙鱼")
    assert "没有专门的长期记忆功能" not in out
    assert "需要管理员权限" in out
