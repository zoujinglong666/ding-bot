# -*- coding: utf-8 -*-
"""意图层回归矩阵：同一个问法族必须稳定落到同一意图，避免逐个补正则。

注意：本文件使用合成数据验证解析/路由逻辑；真实组织架构、成员数量和职位
断言在 tests/test_real_org.py（需要 RUN_REAL_ORG=1），不引用其他机器人日志。
"""
from unittest.mock import patch
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot
import directory_tools
import document_tools

CASES = [
    ("[引用消息] 昨天在网上搜过。\n我的主管是谁", "leader", {"target": "本人"}),
    ("不要联网，我的主管是谁", "leader", {"target": "本人"}),
    ("去网上查一下明天的天气", "web_search", {}),
    # 岗位查询
    ("行政主管是谁", "role_members", {"role": "行政主管"}),
    ("谁是HRBP", "role_members", {"role": "HRBP"}),
    ("有哪些前端工程师", "role_members", {"role": "前端工程师"}),
    ("哪些人是行政主管", "role_members", {"role": "行政主管"}),
    # 部门成员
    ("行政部有哪些人", "dept_members", {"dept": "行政部"}),
    ("人力资源部的成员", "dept_members", {"dept": "人力资源部"}),
    ("前端组的人有哪些", "dept_members", {"dept": "前端组"}),
    # 本人属性
    ("我的部门是什么", "self_attribute", {"attribute": "部门"}),
    ("我在哪个部门", "self_attribute", {"attribute": "部门"}),
    ("我的工号是多少", "self_attribute", {"attribute": "工号"}),
    # 汇报线
    ("我的主管是谁", "leader", {"target": "本人"}),
    ("窦凯的主管是谁", "leader", {"target": "窦凯"}),
    # 汇报关系
    ("窦凯是不是我的上级", "relationship", {"person": "窦凯"}),
    ("我是不是窦凯的上级", "relationship", {"person": "窦凯"}),
    # 人物档案
    ("窦凯是谁，是不是老板", "person_profile", {"target": "窦凯"}),
    # 高管/管理层类别
    ("你把创通的高管全部列出来", "executives", {"category": "高管"}),
    ("公司管理层都有谁", "executives", {"category": "管理层"}),
    # 联系方式（依赖上一轮名单）
    ("我要他们的联系方式", "contact_info", {}),
    # 文档链接
    ("把11月绩效文档链接找到发群里", "document_qa", {"doc": "11月绩效"}),
    ("把员工手册找到发群里", "document_qa", {"doc": "员工手册"}),
    # 不该被人员意图吞掉
    ("明天有什么会", "general", {}),
    ("绩效问题应该问哪个HR", "general", {}),
    ("我是谁", "general", {}),
    ("XX需求文档的验收标准是什么", "general", {}),
]


def test_intent_matrix():
    for q, want_intent, want_slots in CASES:
        got = reply_bot.classify_intent(q)
        assert got["intent"] == want_intent, f"{q} -> {got}"
        for k, v in want_slots.items():
            assert got["slots"].get(k) == v, f"{q} slots={got['slots']}"
    print(f"意图矩阵 {len(CASES)} 条 ✅")


def test_leader_chain_helpers():
    obs = (
        "姓名：Carter（邹京龙）\n职位：前端开发工程师\n部门：前端组\n"
        "直属主管：钉钉通讯录未维护；所属「前端组」负责人：Zeus（张政香）\n"
        "上一级「数据信息中心」负责人：Wing（张永帅）"
    )
    leaders = reply_bot._leader_names(obs)
    assert any("Zeus" in x for x in leaders)
    assert any("Wing" in x for x in leaders)
    assert reply_bot._person_in_names("Zeus（张政香）", leaders)
    assert reply_bot._person_in_names("张政香", leaders)
    assert not reply_bot._person_in_names("窦凯", leaders)
    print("汇报链姓名匹配 ✅")


def test_dept_members_two_step():
    old = directory_tools.run_dws_json
    calls = []

    async def fake(args, timeout=60):
        calls.append(args)
        if args[2] == "search":
            return {"result": {"items": [
                {"deptId": "d1", "name": "人力资源部-行政部"}]}}
        return {"result": {"userlist": [
            {"name": "Judy(张慧)", "title": "<red>行政主管</red>", "userId": "u1"},
            {"name": "Merry(钟小翠)", "title": "行政主管", "userId": "u2"},
        ]}}

    directory_tools.run_dws_json = fake
    try:
        out = asyncio.run(reply_bot._tool_search_contact({"dept": "行政部"}, {}))
    finally:
        directory_tools.run_dws_json = old
    assert calls[0][2] == "search" and calls[1][2] == "list-members"
    assert "查到「人力资源部-行政部」的 2 位成员" in out
    assert "Judy" in out and "Merry" in out

    async def ambiguous(args, timeout=60):
        return {"result": {"items": [
            {"deptId": "d1", "name": "人力资源部-行政部"},
            {"deptId": "d2", "name": "董办-行政部"},
        ]}}

    directory_tools.run_dws_json = ambiguous
    try:
        out = asyncio.run(reply_bot._tool_search_contact({"dept": "行政部"}, {}))
    finally:
        directory_tools.run_dws_json = old
    assert "匹配到 2 个部门" in out and "董办-行政部" in out
    print("部门查询两步解析与多候选 ✅")


def test_dept_full_path():
    q = "创通易购-数据信息中心-测试组有几个人"
    assert reply_bot._extract_dept_query(q) == "创通易购-数据信息中心-测试组"
    old = directory_tools.run_dws_json
    calls = []

    async def fake(args, timeout=60):
        calls.append(args)
        if args[2] == "search":
            return {"deptList": [
                {"deptId": 988606537,
                 "deptName": "创通易购-数据信息中心-<red>测试组</red>"},
                {"deptId": 856705376,
                 "deptName": "创通易购-产品中心-产品二部-<red>测试组</red>"},
            ]}
        return {"deptUserList": [
            {"userInfo": {"name": "仕维（李仕维）", "userId": "u1"}},
            {"userInfo": {"name": "罗婷（罗婷）", "userId": "u2"}},
            {"userInfo": {"name": "Huimin（许惠敏）", "userId": "u3"}},
            {"userInfo": {"name": "Luka（刘朴）", "userId": "u4"}},
        ]}

    directory_tools.run_dws_json = fake
    try:
        out = asyncio.run(reply_bot._tool_search_contact(
            {"dept": "创通易购-数据信息中心-测试组"}, {}))
    finally:
        directory_tools.run_dws_json = old
    assert calls[0][2] == "search" and calls[0][4] == "测试组"
    assert calls[1][:3] == ["contact", "dept", "list-members"]
    assert "988606537" in calls[1]
    assert "许惠敏" in out
    print("完整部门路径解析 ✅")


def test_dept_exact_path():
    assert reply_bot._extract_dept_query("数据信息中心部门有几个人") == "数据信息中心"
    old = directory_tools.run_dws_json
    calls = []

    async def fake(args, timeout=60):
        calls.append(args)
        if args[2] == "search":
            return {"deptList": [
                {"deptId": 988606537, "deptName": "创通易购-<red>数据信息中心</red>-测试组"},
                {"deptId": 988543560, "deptName": "创通易购-<red>数据信息中心</red>-产品组"},
                {"deptId": 829396943, "deptName": "创通易购-<red>数据信息中心</red>"},
            ]}
        return {"deptUserList": [
            # 真实通讯录：数据信息中心直属成员只有 Wing；测试组等子组单独统计
            {"userInfo": {"name": "Wing（张永帅）", "userId": "u1"}},
        ]}

    directory_tools.run_dws_json = fake
    try:
        out = asyncio.run(reply_bot._search_dept_members("数据信息中心"))
    finally:
        directory_tools.run_dws_json = old
    assert calls[1][:3] == ["contact", "dept", "list-members"]
    assert "829396943" in calls[1]
    assert "Wing" in out and "数据信息中心" in out
    assert "测试组" not in out and "产品组" not in out
    print("部门精确匹配 ✅")


def test_dept_count_and_names():
    old = reply_bot._tool_search_contact

    async def fake(args, ctx):
        return ("查到「数据信息中心」含子部门共 32 位成员"
                "（直属 1 位；子部门 31 位）（仅公开字段）：\n"
                "- Wing（张永帅）\n- Huimin（许惠敏）")

    reply_bot._tool_search_contact = fake
    try:
        out = asyncio.run(reply_bot.maybe_answer_dept_members(
            "c", "邹京龙", "数据信息中心部门有几个人，以及分别是谁",
            sender_id="u",
            slots={"dept": "数据信息中心", "answer_shape": "count"}))
        out2 = asyncio.run(reply_bot.maybe_answer_dept_members(
            "c", "邹京龙", "数据信息中心部门有几个人",
            sender_id="u",
            slots={"dept": "数据信息中心", "answer_shape": "count"}))
    finally:
        reply_bot._tool_search_contact = old
    assert "32" in out and "Wing" in out and "许惠敏" in out
    assert "32" in out2 and "Wing" not in out2  # 只问数量时不带名单
    print("部门数量+名单组合回答 ✅")


def test_exec_title_taxonomy():
    assert reply_bot._title_is_executive("董事长")
    assert reply_bot._title_is_executive("总经理")
    assert reply_bot._title_is_executive("IT总监")
    assert not reply_bot._title_is_executive("总经理助理")
    assert not reply_bot._title_is_executive("前端开发工程师")
    assert reply_bot._title_is_top("董事长")
    assert not reply_bot._title_is_top("总经理助理")
    print("高管职位口径 ✅")


def test_profile_exec_answer():
    obs1 = "姓名：Kevin（窦凯）\n职位：董事长\n部门：董办"
    out = reply_bot._render_profile_answer("窦凯", obs1, "窦凯是不是高管", "邹京龙")
    assert "属于高管" in out
    out2 = reply_bot._render_profile_answer("窦凯", obs1, "窦凯是不是老板", "邹京龙")
    assert "老板" in out2
    obs3 = "姓名：Eris（尹丽慧）\n职位：总经理助理\n部门：采购部"
    out3 = reply_bot._render_profile_answer("Eris", obs3, "Eris是不是高管", "邹京龙")
    assert "不属于高管" in out3
    out4 = reply_bot._render_profile_answer("Eris", obs3, "Eris是不是老板", "邹京龙")
    assert "不属于管理层" in out4
    print("档案高管/老板判定 ✅")


def test_exec_search_filter_sort():
    old = reply_bot.run_dws_json

    async def fake(args, timeout=60):
        kw = args[4]
        data = {
            "董事长": [{"name": "Kevin(窦凯)", "title": "董事长", "userId": "u1"}],
            "总经理": [{"name": "GM", "title": "总经理", "userId": "u2"},
                       {"name": "Eris", "title": "总经理助理", "userId": "u3"}],
            "总监": [{"name": "Wing", "title": "IT总监", "userId": "u4"}],
        }
        return {"result": data.get(kw, [])}

    reply_bot.run_dws_json = fake
    try:
        people = asyncio.run(reply_bot._search_people_by_titles(
            list(reply_bot.EXEC_TITLE_INCLUDE), list(reply_bot.EXEC_TITLE_EXCLUDE)))
    finally:
        reply_bot.run_dws_json = old
    assert [p["name"] for p in people] == ["Kevin(窦凯)", "GM", "Wing"]
    print("高管检索过滤/排序 ✅")


def test_normalize_intent_result():
    fallback = {"intent": "general", "slots": {}, "confidence": 0.5}
    obj = {
        "intent": "executives", "goal": "列出高管",
        "slots": {"category": "高管"},
        "criteria": {"include": ["董事长", "总经理"], "exclude": ["助理"]},
        "answer_shape": "count", "confidence": 0.93,
    }
    res = reply_bot._normalize_intent_result(obj, fallback)
    assert res["intent"] == "executives" and res["answer_shape"] == "count"
    assert "董事长" in res["slots"]["criteria_include"]
    assert "助理" in res["slots"]["criteria_exclude"]
    assert "主管" in res["slots"]["criteria_exclude"]  # 默认排除项必须合并
    bad = reply_bot._normalize_intent_result(
        {"intent": "nonsense", "confidence": 0.2}, fallback)
    assert bad["intent"] == "general"
    print("大模型意图结果归一化 ✅")


def test_exec_count_answer():
    old = reply_bot._search_people_by_titles

    async def fake(include, exclude, deadline=None):
        return [{"name": "Kevin", "title": "董事长"},
                {"name": "Buddy", "title": "总经理"}]

    reply_bot._search_people_by_titles = fake
    try:
        out = asyncio.run(reply_bot.maybe_answer_title_class(
            "c", "邹京龙", "公司有多少高管", sender_id="u",
            slots={"category": "高管", "criteria_include": ["董事长", "总经理"],
                   "criteria_exclude": ["助理"], "answer_shape": "count"}))
    finally:
        reply_bot._search_people_by_titles = old
    assert "2 位" in out
    print("高管数量型回答 ✅")


def test_role_count_answer():
    old = reply_bot._tool_search_contact

    async def fake(args, ctx):
        return "查到 3 位职位为「行政主管」的人员（仅公开字段）：\n- Judy"

    reply_bot._tool_search_contact = fake
    try:
        out = asyncio.run(reply_bot.maybe_answer_role_question(
            "c", "邹京龙", "有多少个行政主管", sender_id="u",
            slots={"role": "行政主管", "answer_shape": "count"}))
    finally:
        reply_bot._tool_search_contact = old
    assert "3 位" in out
    print("岗位数量型回答 ✅")


def test_contact_helpers(tmp_path, monkeypatch):
    monkeypatch.setattr(reply_bot, "HISTORY_FILE", str(tmp_path / "histories.json"))
    obs = ("查到 2 位职位为「行政主管」的人员（仅公开字段）：\n"
           "- Judy(张慧) | 职位: 行政主管 | 部门: 行政部\n"
           "- Merry(钟小翠) | 职位: 行政主管")
    people = reply_bot._parse_people_from_text(obs)
    assert people[0]["name"] == "Judy(张慧)"
    assert people[0]["title"] == "行政主管"
    assert people[0]["dept"] == "行政部"
    lines = reply_bot._format_contact_lines(
        [{"name": "Wing（张永帅）", "title": "IT总监"}],
        {"Wing（张永帅）": {
            "orgTitle": "IT总监", "jobNumber": "CT00637", "orgAuthEmail": None,
            "orgUserId": "1715137462312574",
            "depts": [{"deptName": "数据信息中心"}],
        }})
    line = lines[0]
    assert "IT总监" in line and "CT00637" in line and "数据信息中心" in line
    assert "1715137462312574" in line
    assert "邮箱:" not in line  # 空字段不能编造
    reply_bot.histories.clear()
    reply_bot.record_history("c", "q1", "a1", "u")
    ctx = reply_bot._recent_context("c", "u")
    assert "q1" in ctx and "a1" in ctx
    chunks = reply_bot._split_text("x\n" * 2000)
    assert len(chunks) > 1 and all(len(c) <= 3500 for c in chunks)
    print("联系方式上下文/字段格式化 ✅")


@patch.object(reply_bot, "ADMIN_IDS", ["test-admin"])
@patch.object(reply_bot, "OWNER_IDS", ["test-admin"])
def test_contact_privacy_and_owner_dm():
    out = asyncio.run(reply_bot.maybe_answer_contact_info(
        "c", "张三", "我要他们的联系方式", sender_id="u"))
    assert "隐私" in out

    old_lookup = reply_bot._lookup_profile_by_name
    old_dm = reply_bot.send_owner_dm
    sent = {}

    async def fake_lookup(name, deadline=None):
        return {"orgTitle": "IT总监", "jobNumber": "CT00637",
                "orgAuthEmail": None, "orgUserId": "u1",
                "depts": [{"deptName": "数据信息中心"}]}

    async def fake_dm(text, timeout=20):
        sent["text"] = text
        return True

    reply_bot._lookup_profile_by_name = fake_lookup
    reply_bot.send_owner_dm = fake_dm
    reply_bot.last_people[("c", "邹京龙")] = [
        {"name": "Wing（张永帅）", "title": "IT总监"}]
    try:
        out = asyncio.run(reply_bot.maybe_answer_contact_info(
            "c", "邹京龙", "我要他们的联系方式", sender_id="test-admin",
            slots={"target": "他们"}))
    finally:
        reply_bot._lookup_profile_by_name = old_lookup
        reply_bot.send_owner_dm = old_dm
        reply_bot.last_people.pop(("c", "邹京龙"), None)
    assert "私聊" in out
    assert "CT00637" in sent["text"] and "手机号" in sent["text"]

    # 没有上一轮名单时，直接问「高管的联系方式」也能按类别拉人
    old_search = reply_bot._search_people_by_titles
    called = {}

    async def fake_search(include, exclude, deadline=None):
        called["yes"] = True
        return [{"name": "Wing（张永帅）", "title": "IT总监"}]

    reply_bot._search_people_by_titles = fake_search
    reply_bot._lookup_profile_by_name = fake_lookup
    reply_bot.send_owner_dm = fake_dm
    reply_bot.last_people.pop(("c", "邹京龙"), None)
    try:
        out2 = asyncio.run(reply_bot.maybe_answer_contact_info(
            "c", "邹京龙", "把高管的联系方式发我", sender_id="test-admin",
            slots={"category": "高管", "criteria_include": ["总监"],
                   "criteria_exclude": ["助理"]}))
    finally:
        reply_bot._search_people_by_titles = old_search
        reply_bot._lookup_profile_by_name = old_lookup
        reply_bot.send_owner_dm = old_dm
        reply_bot.last_people.pop(("c", "邹京龙"), None)
    assert called.get("yes") and "私聊" in out2
    print("联系方式隐私与私聊 ✅")


@patch.object(reply_bot, "ADMIN_IDS", ["u"])
def test_doc_link_answer():
    assert reply_bot._extract_doc_query("把11月绩效文档链接找到发群里") == "11月绩效"
    assert reply_bot._extract_doc_query("帮我找一下XX需求文档") == "XX需求"
    assert reply_bot._extract_doc_query("把员工手册找到发群里") == "员工手册"
    old = reply_bot._tool_search_drive

    async def fake(args, ctx):
        return ("找到以下文档（搜索词: 11月绩效）：\n"
                "- [11月绩效.xlsx](https://alidocs.dingtalk.com/i/nodes/abc123)")

    reply_bot._tool_search_drive = fake
    try:
        out = asyncio.run(reply_bot.maybe_answer_doc_link(
            "c", "邹京龙", "把11月绩效文档链接找到发群里", sender_id="u",
            slots={"doc": "11月绩效"}))
    finally:
        reply_bot._tool_search_drive = old
    assert "https://alidocs.dingtalk.com/i/nodes/abc123" in out
    assert "11月绩效" in out

    old_find = document_tools._doc_find_once

    async def fake_find(query, timeout=20):
        return [{"name": "创通新科集团-员工手册.pdf", "nodeId": "t1",
                 "url": "https://alidocs.dingtalk.com/i/nodes/t1", "type": "doc"}]

    document_tools._doc_find_once = fake_find
    try:
        out2 = asyncio.run(reply_bot.dws_drive_search("员工手册-测试"))
    finally:
        document_tools._doc_find_once = old_find
    assert "https://alidocs.dingtalk.com/i/nodes/t1" in out2
    print("文档链接确定性回答 ✅")


def test_fallback_sub_questions():
    subs = reply_bot._fallback_sub_questions("数据信息中心部门有几个人，以及分别是谁")
    types = [s["answer_type"] for s in subs]
    assert "count" in types and "list" in types, subs
    assert reply_bot._fallback_sub_questions("窦凯是不是我的上级")[0]["answer_type"] == "boolean"
    assert reply_bot._fallback_sub_questions("把员工手册找到发群里")[0]["answer_type"] == "link"
    print("子问题拆解兜底 ✅")


def test_verify_task_completion():
    subs = [{"text": "有多少人", "answer_type": "count"},
            {"text": "分别是谁", "answer_type": "list"}]
    assert reply_bot.verify_task_completion("数据信息中心共 32 位成员", subs) == [subs[1]]
    full = "数据信息中心共 32 位成员：\n- Wing（张永帅）\n- 许惠敏"
    assert reply_bot.verify_task_completion(full, subs) == []
    print("子问题覆盖校验 ✅")


def test_ensure_answer_complete_auto_fill():
    old = reply_bot.maybe_answer_dept_members
    calls = []

    async def fake(chat_id, sender, question, deadline=None, sender_id="", slots=None):
        calls.append((slots or {}).get("answer_shape"))
        if (slots or {}).get("answer_shape") == "list":
            return "查到「数据信息中心」含子部门共 32 位成员：\n- Wing（张永帅）\n- 许惠敏"
        return "查到「数据信息中心」含子部门共 32 位成员"

    reply_bot.maybe_answer_dept_members = fake
    intent = {"intent": "dept_members", "slots": {"dept": "数据信息中心"},
              "answer_shape": "count",
              "sub_questions": [{"text": "有多少人", "answer_type": "count"},
                                {"text": "分别是谁", "answer_type": "list"}]}
    try:
        out = asyncio.run(reply_bot.ensure_answer_complete(
            "c", "邹京龙", "数据信息中心部门有几个人，以及分别是谁",
            "查到「数据信息中心」含子部门共 32 位成员", intent, "u"))
    finally:
        reply_bot.maybe_answer_dept_members = old
    assert "许惠敏" in out and "Wing" in out, out
    assert "list" in calls and "count" not in calls, calls
    print("发送前自检与自动补答 ✅")


def test_ensure_answer_complete_notice():
    old = reply_bot.maybe_answer_dept_members

    async def fake(chat_id, sender, question, deadline=None, sender_id="", slots=None):
        return None  # 补不到

    reply_bot.maybe_answer_dept_members = fake
    intent = {"intent": "dept_members", "slots": {"dept": "数据信息中心"},
              "answer_shape": "count",
              "sub_questions": [{"text": "有多少人", "answer_type": "count"},
                                {"text": "分别是谁", "answer_type": "list"}]}
    try:
        out = asyncio.run(reply_bot.ensure_answer_complete(
            "c", "邹京龙", "数据信息中心部门有几个人，以及分别是谁",
            "查到「数据信息中心」含子部门共 32 位成员", intent, "u"))
    finally:
        reply_bot.maybe_answer_dept_members = old
    assert "暂时没拿到可靠信息" in out, out
    print("补答失败明确说明 ✅")


def test_compound_extraction_and_execution():
    q = "找到员工手册链接私聊发给我 完成之后再生成一张美女图发到这个群里"
    # 文档名不能被指令词污染
    assert reply_bot._extract_doc_query(q) == "员工手册"
    has_image, has_doc, clauses = reply_bot._detect_compound_actions(q)
    assert has_image and has_doc, clauses
    assert reply_bot._extract_image_prompt("生成一张美女图发到这个群里") == "美女"
    # 单一文档请求不应被当成复合指令
    single_img, single_doc, _ = reply_bot._detect_compound_actions("把员工手册找到发群里")
    assert single_doc and not single_img

    old_search = reply_bot._tool_search_drive
    old_img = reply_bot.generate_image
    old_dm = reply_bot.send_owner_dm
    old_reply = reply_bot.send_reply
    old_owner = reply_bot.is_owner
    sent = {"dm": None, "group": []}

    async def fake_search(args, ctx):
        return "找到以下文档：\n- [员工手册.pdf](https://alidocs.dingtalk.com/i/nodes/t1)"

    async def fake_img(prompt, timeout=150):
        return "https://example.com/beauty.png"

    async def fake_dm(text, timeout=20):
        sent["dm"] = text
        return True

    async def fake_reply(chat_id, text):
        sent["group"].append(text)
        return True

    reply_bot._tool_search_drive = fake_search
    reply_bot.generate_image = fake_img
    reply_bot.send_owner_dm = fake_dm
    reply_bot.send_reply = fake_reply
    reply_bot.is_owner = lambda name="", sid="": True
    try:
        out = asyncio.run(reply_bot.maybe_handle_compound(
            "c", "邹京龙", q, "owner", None, True))
    finally:
        reply_bot._tool_search_drive = old_search
        reply_bot.generate_image = old_img
        reply_bot.send_owner_dm = old_dm
        reply_bot.send_reply = old_reply
        reply_bot.is_owner = old_owner
    assert out and "员工手册" in out and "图片" in out, out
    assert sent["dm"] and "alidocs" in sent["dm"]  # 文档已私聊主人
    assert any("beauty.png" in m for m in sent["group"])  # 图片已发群
    print("复合指令拆解与执行 ✅")


def test_web_cue_forces_search():
    q = "去网上查一下窦凯的资料"
    assert reply_bot._looks_like_web_search(q)
    assert reply_bot._web_query(q) == "窦凯", reply_bot._web_query(q)
    assert reply_bot._looks_like_web_search("帮我联网查一下英伟达股价")
    assert not reply_bot._looks_like_web_search("窦凯是谁")
    plan = asyncio.run(reply_bot._make_plan("c", "t", q, None, is_admin_user=True))
    assert plan and plan["need_tools"], plan
    assert [s["tool"] for s in plan["steps"]] == ["search_web"], plan
    print("联网诉求强制 search_web ✅")


def test_location_question_not_document():
    # 「X在哪里」是通用/地理知识，不能误判成找文档
    assert reply_bot.classify_intent("中国脐橙之乡在哪里")["intent"] != "document_qa"
    assert reply_bot.classify_intent("深圳在哪里")["intent"] != "document_qa"
    # 真正的文档诉求仍要识别成 document_qa
    assert reply_bot.classify_intent("把员工手册找到发群里")["intent"] == "document_qa"
    assert reply_bot.classify_intent("把11月绩效文档链接找到发群里")["intent"] == "document_qa"
    assert reply_bot.classify_intent("员工手册在哪里")["intent"] == "document_qa"
    print("位置问题不误判文档 ✅")


def test_prompt_has_current_date():
    msgs = reply_bot.build_messages("c", "邹京龙", "最新金价")
    sys = msgs[0]["content"]
    year = str(reply_bot._current_dt().year)
    assert "当前时间" in sys and year in sys, sys[:120]
    assert "今年" in sys
    print("提示词注入当前日期 ✅")


def test_send_dm_tool_registered():
    assert "send_dm" in reply_bot.TOOL_REGISTRY
    assert "send_dm" in reply_bot.OWNER_ONLY_TOOLS
    assert "send_dm" not in reply_bot._planner_catalog(True)  # 写操作不进初始计划
    assert "send_dm" not in reply_bot._planner_catalog(False)
    print("send_dm 注册与权限 ✅")


def test_send_dm_parses_success(monkeypatch):
    """真实成功输出是 ok/success=true，不能被误判为失败。"""
    sample = ('{"identity":"user","ok":true,"result":{"success":true},'
              '"tool":"send_personal_message"}')

    async def fake(*a, **k):
        return sample

    monkeypatch.setattr(reply_bot, "run_dws", fake)
    out = asyncio.run(reply_bot._tool_send_dm({"name": "赖福彬", "text": "今晚九点开会"}, {}))
    assert "已私聊发送" in out and "失败" not in out, out


if __name__ == "__main__":
    test_intent_matrix()
    test_leader_chain_helpers()
    test_dept_members_two_step()
    test_dept_full_path()
    test_dept_exact_path()
    test_dept_count_and_names()
    test_exec_title_taxonomy()
    test_profile_exec_answer()
    test_exec_search_filter_sort()
    test_normalize_intent_result()
    test_exec_count_answer()
    test_role_count_answer()
    test_contact_helpers()
    test_contact_privacy_and_owner_dm()
    test_doc_link_answer()
    test_fallback_sub_questions()
    test_verify_task_completion()
    test_ensure_answer_complete_auto_fill()
    test_ensure_answer_complete_notice()
    test_compound_extraction_and_execution()
    test_web_cue_forces_search()
    test_location_question_not_document()
    test_prompt_has_current_date()
    test_send_dm_tool_registered()
    print("\n全部意图层单测通过 ✅")


def test_intent_normalizes_ambiguous_model_output():
    fallback = reply_bot.classify_intent("公司高管有哪些")
    result = reply_bot._normalize_intent_result(
        {"intent": "executives", "need_clarify": "false", "criteria": {"include": "总监"}},
        fallback,
    )
    assert result["need_clarify"] is False
    assert "总监" in result["slots"]["criteria_include"]
    assert "监" not in result["slots"]["criteria_include"]
