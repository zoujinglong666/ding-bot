# -*- coding: utf-8 -*-
"""真实组织架构集成测试：直接调用 dws 查询真实部门/成员/职位，不使用 mock，
也不引用其他机器人（biubiubiu）的日志或答案。

运行方式（需要本机 dws 已登录）：
    $env:RUN_REAL_ORG='1'; python -m pytest tests/test_real_org.py -q
默认跳过，避免 CI 环境没有钉钉登录时误报。
"""
import asyncio
import os
import sys

import pytest
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

import reply_bot

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_REAL_ORG") != "1",
    reason="需要真实 dws 登录；设置 RUN_REAL_ORG=1 后运行",
)


def _run(coro):
    return asyncio.run(coro)


def _plain(name: str) -> str:
    return (name or "").replace("<red>", "").replace("</red>", "").strip()


def test_real_top_level_departments():
    data = _run(reply_bot.run_dws_json(
        ["contact", "dept", "search", "--query", "创通易购", "-f", "json"],
        timeout=45))
    names = {_plain(d.get("deptName")) for d in (data or {}).get("deptList", [])
             if isinstance(d, dict)}
    for want in (
        "创通易购-董办",
        "创通易购-运营中心",
        "创通易购-产品中心",
        "创通易购-数据信息中心",
        "创通易购-人力资源部",
        "创通易购-财务部",
        "创通易购-供应链中心",
        "创通易购-品质部",
    ):
        assert want in names, f"真实组织架构缺少 {want}；实际={sorted(names)}"


def test_real_test_team_members():
    out = _run(reply_bot._search_dept_members("创通易购-数据信息中心-测试组"))
    assert "4 位成员" in out, out
    for name in ("李仕维", "罗婷", "刘朴", "许惠敏"):
        assert name in out, out


def test_real_data_center_total_members():
    out = _run(reply_bot._search_dept_members("创通易购-数据信息中心"))
    assert "含子部门共 32 位成员" in out, out
    assert "直属 1 位" in out and "子部门 31 位" in out, out
    assert "张永帅" in out and "许惠敏" in out, out


def test_real_executive_titles():
    profiles = {}
    for name in ("窦凯", "戴远军", "沈军", "尹丽慧", "王彦辉"):
        data = _run(reply_bot.run_dws_json(
            ["contact", "+lookup", "--name", name, "-f", "json"], timeout=45))
        profiles[name] = ((data or {}).get("data") or {}).get("profile") or {}
    assert profiles["窦凯"].get("orgTitle") == "董事长"
    assert profiles["戴远军"].get("orgTitle") == "总裁"
    assert profiles["沈军"].get("orgTitle") == "总经理"
    assert profiles["尹丽慧"].get("orgTitle") == "总经理助理"
    assert profiles["王彦辉"].get("orgTitle") == "品质总监"
    assert reply_bot._title_is_executive("董事长")
    assert reply_bot._title_is_executive("总裁")
    assert reply_bot._title_is_executive("总经理")
    assert not reply_bot._title_is_executive("总经理助理")


def _owner_id() -> str:
    return (os.getenv("OWNER_OPEN_DINGTALK_IDS")
            or os.getenv("ADMIN_OPEN_DINGTALK_IDS") or "").split(",")[0].strip()


def test_real_role_answer():
    out = _run(reply_bot.maybe_answer_role_question(
        "c", "邹京龙", "行政主管是谁", sender_id=_owner_id()))
    assert "3 位" in out, out
    for name in ("Judy", "Merry", "Samantha"):
        assert name in out, out


def test_real_leader_answer():
    out = _run(reply_bot.maybe_answer_leader_question(
        "c", "邹京龙", "我的主管是谁", sender_id=_owner_id()))
    assert "张政香" in out, out
    assert "主管" in out, out


def test_real_self_department():
    out = _run(reply_bot.maybe_answer_self_attribute(
        "c", "邹京龙", "我的部门是什么", sender_id=_owner_id()))
    assert "前端组" in out, out


def test_real_profile_answer():
    out = _run(reply_bot.maybe_answer_person_profile(
        "c", "邹京龙", "窦凯是谁", sender_id=_owner_id()))
    assert "董事长" in out and "窦凯" in out, out
    assert "你所在采购部" not in out, out


def test_real_contact_fields():
    prof = _run(reply_bot._lookup_profile_by_name("张永帅"))
    line = reply_bot._format_contact_lines(
        [{"name": "Wing（张永帅）", "title": "IT总监"}],
        {"Wing（张永帅）": prof})[0]
    assert "IT总监" in line and "CT00637" in line, line
    assert "数据信息中心" in line, line
    assert "邮箱:" not in line, line  # 空字段不编造


def test_real_doc_link_answer():
    out = _run(reply_bot.maybe_answer_doc_link(
        "c", "邹京龙", "把员工手册找到发群里", sender_id=_owner_id()))
    assert "alidocs.dingtalk.com" in out, out
    assert "员工手册" in out, out


def test_real_exec_answer_excludes_assistant():
    out = _run(reply_bot.maybe_answer_title_class(
        "c", "邹京龙", "把创通的高管全部列出来", sender_id=_owner_id(),
        slots={"category": "高管", "answer_shape": "list"}))
    for name in ("窦凯", "戴远军", "沈军"):
        assert name in out, out
    assert "尹丽慧" not in out, out  # 总经理助理不属于高管


def test_real_dept_count_answer():
    out = _run(reply_bot.maybe_answer_dept_members(
        "c", "邹京龙", "数据信息中心部门有几个人，以及分别是谁",
        sender_id=_owner_id(),
        slots={"dept": "数据信息中心", "answer_shape": "count"}))
    assert "32" in out and "31" in out, out
    assert "张永帅" in out and "许惠敏" in out, out


def test_real_executive_search_contains_core_people():
    people = _run(reply_bot._search_people_by_titles(
        list(reply_bot.EXEC_TITLE_INCLUDE),
        list(reply_bot.EXEC_TITLE_EXCLUDE)))
    text = "\n".join(f"{p.get('name')} {p.get('title')}" for p in people)
    assert "窦凯" in text and "董事长" in text, text
    assert "戴远军" in text and "总裁" in text, text
    assert "沈军" in text and "总经理" in text, text
    assert "尹丽慧" not in text, text  # 总经理助理不属于高管


def test_real_compound_doc_and_image():
    """复合指令真实验收：真实 dws 找「员工手册」→私聊，真实画图→发群（发送被捕获，不刷屏）。

    对应群里的真实提问「找到员工手册链接私聊发给我 完成之后再生成一张美女图发到这个群里」。
    """
    old_dm = reply_bot.send_owner_dm
    old_reply = reply_bot.send_reply
    old_owner = reply_bot.is_owner
    sent = {"dm": None, "group": []}

    async def fake_dm(text, timeout=20):
        sent["dm"] = text
        return True

    async def fake_reply(chat_id, text):
        sent["group"].append(text)
        return True

    reply_bot.send_owner_dm = fake_dm
    reply_bot.send_reply = fake_reply
    reply_bot.is_owner = lambda name="", sid="": True
    try:
        out = _run(reply_bot.maybe_handle_compound(
            "c", "邹京龙",
            "找到员工手册链接私聊发给我 完成之后再生成一张美女图发到这个群里",
            _owner_id(), None, True))
    finally:
        reply_bot.send_owner_dm = old_dm
        reply_bot.send_reply = old_reply
        reply_bot.is_owner = old_owner
    assert out and "员工手册" in out, out
    assert sent["dm"] and "alidocs.dingtalk.com" in sent["dm"], sent["dm"]
    assert any("![图片](" in m for m in sent["group"]), sent["group"]
    print(f"复合指令真实验收 out={out}")


def test_real_handle_event_compound_routes():
    """路由层验收：handle_event 必须先走复合指令拆解，而不是被规则误判成单一 document_qa。"""
    old_img = reply_bot.generate_image
    old_dm = reply_bot.send_owner_dm
    old_reply = reply_bot.send_reply
    sent = {"dm": None, "group": []}

    async def fake_img(prompt, timeout=150):
        return "https://example.com/beauty.png"

    async def fake_dm(text, timeout=20):
        sent["dm"] = text
        return True

    async def fake_reply(chat_id, text):
        sent["group"].append(text)
        return True

    reply_bot.generate_image = fake_img
    reply_bot.send_owner_dm = fake_dm
    reply_bot.send_reply = fake_reply
    evt = {
        "conversation_id": reply_bot.BOT_GROUP_ID or reply_bot._bound_group or "",
        "sender": "邹京龙",
        "sender_open_dingtalk_id": _owner_id(),
    }
    try:
        _run(reply_bot.handle_event(
            evt, "找到员工手册链接私聊发给我 完成之后再生成一张美女图发到这个群里"))
    finally:
        reply_bot.generate_image = old_img
        reply_bot.send_owner_dm = old_dm
        reply_bot.send_reply = old_reply
    # 真实找文档 + 私聊 + 发图，三者都要发生；且不能再出现「未找到/不编造」这类漏答话术
    assert sent["dm"] and "alidocs.dingtalk.com" in sent["dm"], sent["dm"]
    assert any("beauty.png" in m for m in sent["group"]), sent["group"]
    assert not any("暂时没拿到可靠信息" in m for m in sent["group"]), sent["group"]


def test_real_web_search():
    """联网搜索真实验收：真实调用 Tavily，返回带链接的结果。未配置 Key 时跳过。"""
    if not reply_bot.TAVILY_API_KEY:
        pytest.skip("未配置 TAVILY_API_KEY，跳过联网搜索真实验收")
    obs = _run(reply_bot.run_tool(
        "search_web", {"query": "OpenAI 最新新闻"}, {"chat_id": "", "sender": "test"}))
    assert "联网搜索" in obs, obs[:300]
    assert "http" in obs, obs[:300]
    assert "查询失败" not in obs, obs[:300]


def test_real_send_dm_dry_run():
    """send_dm 真实验收（dry-run，不真正发送）：能解析到赖福彬的接收人 ID。"""
    out = _run(reply_bot._tool_send_dm(
        {"name": "赖福彬", "text": "私聊通道测试", "dry_run": True}, {}))
    assert "DRY-RUN" in out and "赖福彬" in out, out


def test_real_quoted_context_answered():
    """带 quoted_message 的引用提问，引用正文要进入问题并被真正作答。"""
    evt = {
        "event_id": "quote-real-1", "sender": "邹京龙",
        "sender_open_dingtalk_id": _owner_id(), "conversation_id": "cidQ",
        "type": "user_im_message_receive_group_all",
        "content": "@智能小助手 这些功能你有吗",
        "quoted_message": {"sender": "Felix",
                           "content": "群聊机器人、群聊自动回复、私聊自动回复、群聊+私聊撤回监听、未读消息查看"},
    }
    ok, q = reply_bot.fast_path_ok(evt)
    assert ok and "撤回监听" in q, q
    ans, _ = _run(reply_bot.answer_with_tools("c", "邹京龙", q, _owner_id()))
    print(f"引用问答: {ans[:220]}")
    assert len(ans) > 20, ans
    assert "没有获取" not in ans and "没看到" not in ans, ans


def test_real_knows_current_year():
    """模型必须知道当前是 2026 年，不能把往年当今年。"""
    ans, _ = _run(reply_bot.answer_with_tools(
        "c", "邹京龙", "现在是哪一年", _owner_id()))
    assert str(reply_bot._current_dt().year) in ans, ans


def test_real_location_question_not_doc_notfound():
    """「中国脐橙之乡在哪里」是常识/地理问题，不能去钉盘搜文档后回「未找到」。"""
    ans, _ = _run(reply_bot.answer_with_tools(
        "c", "邹京龙", "中国脐橙之乡在哪里", _owner_id()))
    assert "未找到相关文档" not in ans, ans
    assert "暂时没拿到可靠信息" not in ans, ans
    assert "脐橙" in ans, ans  # 实际作答，而不是空/文档检索话术


def test_real_web_person_query_routes():
    """「去网上查一下窦凯的资料」必须真实走 search_web，而不是内部档案简答。"""
    if not reply_bot.TAVILY_API_KEY:
        pytest.skip("未配置 TAVILY_API_KEY，跳过联网人物查询验收")
    called = {"n": 0}
    old = reply_bot.TOOL_REGISTRY["search_web"]["run"]

    async def wrapped(args, ctx):
        called["n"] += 1
        return await old(args, ctx)

    reply_bot.TOOL_REGISTRY["search_web"]["run"] = wrapped
    try:
        ans, tool_used = _run(reply_bot.answer_with_tools(
            "c", "邹京龙", "去网上查一下窦凯的资料", _owner_id()))
    finally:
        reply_bot.TOOL_REGISTRY["search_web"]["run"] = old
    print(f"窦凯联网回答: {ans[:240]}")
    assert called["n"] >= 1, ans          # 真的调了联网搜索
    assert tool_used, ans
    assert "如需了解其所属部门、汇报线等档案详情" not in ans, ans  # 不再是极简档案模板
