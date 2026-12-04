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


def test_confirmation_does_not_trigger_self_history():
    """确认/寒暄不是「问我过去说过什么」，不应触发原文召回。"""
    import agent_intent as ai
    assert ai._asks_about_self("你回答对了") is False
    assert ai._asks_about_self("谢谢，说得好") is False
    assert ai._asks_about_self("你之前说过什么") is True
    assert ai._asks_about_self("你预测对了吗") is True


def test_chat_evidence_only_when_explicit():
    obs = [{"tool": "search_chat", "structured": True,
            "result": "- 时间：2026-12-01 10:00:00｜发言人：赖福彬｜"
                      "原文：排期改成周五｜messageId：mid1"}]
    # 默认简洁：确认、总结、谁说过——答案已给结论就不附原文
    assert rb._enforce_chat_evidence("主人，谢谢确认", obs, "你回答对了") == "主人，谢谢确认"
    assert rb._enforce_chat_evidence("大家定了周五排期", obs, "总结一下最近讨论") == "大家定了周五排期"
    assert rb._enforce_chat_evidence("赖福彬说过", obs, "谁说过排期") == "赖福彬说过"
    # 明确索要原文：附证据
    out = rb._enforce_chat_evidence("大家定了周五排期", obs, "把原文发出来")
    assert "【消息原文】" in out and "mid1" in out


def test_multi_task_passes_prior_context(monkeypatch):
    """后续子任务应携带前序问答，才能理解「根据画像生成」这类指代。"""
    seen = []

    async def fake_answer(chat_id, sender, question, sender_id="", deadline=None,
                          admin=False, prior_context=""):
        seen.append(prior_context)
        return f"答案：{question}", False

    async def fake_reply(chat_id, text):
        return True

    monkeypatch.setattr(rb, "answer_with_tools", fake_answer)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)
    intent = {"intent": "multi_task", "slots": {
        "subtasks": ["给成员做性格画像", "根据画像生成图片"]}}
    run(rb.maybe_answer_multi_task(
        "g1", "邹京龙", "u1", "先画像再根据画像生成图片", intent,
        time.monotonic() + 200, True))
    assert seen[0] == ""
    assert "给成员做性格画像" in seen[1]


def test_tool_result_keeps_more_content():
    from agent_core.context import prune_tool_result
    text = "\n".join(f"- 成员{i} | 职位: 产品经理 | 部门: 前端组" for i in range(30))
    out = prune_tool_result(text, max_chars=2400)
    assert "中间已裁剪" not in out  # 30 行短文本在 2400 内完整保留
    assert "成员29" in out
