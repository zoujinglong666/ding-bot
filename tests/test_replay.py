# -*- coding: utf-8 -*-
"""日志回放用例：把线上出现过的 badcase 固化为断言，改完代码自动回归。

用例取自 reply_bot.out.log 的真实对话；外部依赖（dws / 钉钉 API / LLM）全部 mock，
跑 pytest 即可验证，不需要在群里发消息。
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb
import directory_tools


def run(coro):
    return asyncio.run(coro)


def _deadline():
    return time.monotonic() + 60


ADMIN_CTX = {"chat_id": "c", "sender": "邹京龙", "sender_id": "admin-id"}


def test_top_leader_with_quoted_context(monkeypatch):
    """引用消息里问「最大的领导是谁」：必须答出董事长，不能回「查不到」"""
    async def fake_search(keyword):
        if keyword == "董事长":
            return [{"name": "Kevin(窦凯)", "title": "董事长", "_title": "董事长",
                     "deptName": "董办", "userId": "u1"}]
        return []

    async def fake_detail(args, ctx):
        return "姓名：Kevin（窦凯）\n职位：董事长\n"

    monkeypatch.setattr(rb, "_search_people_by_title", fake_search)
    monkeypatch.setattr(rb, "_tool_user_detail", fake_detail)
    monkeypatch.setattr(rb, "is_admin", lambda *a, **k: True)
    question = (
        "[引用 ] 全集团（含子部门）共 **712 人**。\n"
        "「创通易购」一级部门：董办（19 人）\n"
        "需要某个部门的完整名单，可以问我「XX部门有哪些人」。\n"
        " 最大的领导是谁 告诉我"
    )
    answer = run(rb.maybe_answer_top_leader("c", "邹京龙", question, _deadline(), "admin-id"))
    assert answer and "窦凯" in answer and "董事长" in answer
    assert "查不到" not in answer


def test_specific_role_not_hijacked(monkeypatch):
    """明确问「总裁是谁」时只查总裁，不能被董事长截胡"""
    async def fake_search(keyword):
        data = {
            "董事长": [{"name": "Kevin(窦凯)", "title": "董事长", "_title": "董事长"}],
            "总裁": [{"name": "Chris(戴远军)", "title": "总裁", "_title": "总裁"}],
        }
        return data.get(keyword, [])

    monkeypatch.setattr(rb, "_search_people_by_title", fake_search)
    monkeypatch.setattr(rb, "is_admin", lambda *a, **k: False)
    answer = run(rb.maybe_answer_top_leader("c", "赖福彬", "总裁是谁", _deadline(), "u2"))
    assert answer and "戴远军" in answer and "窦凯" not in answer


def test_top_leader_guards():
    """助理岗位、部门范围的问题不能走「一把手」逻辑"""
    assert run(rb.maybe_answer_top_leader("c", "x", "董事长助理是谁", _deadline(), "")) is None
    assert run(rb.maybe_answer_top_leader("c", "x", "我们组最大的领导是谁", _deadline(), "")) is None


def test_meta_statement_not_person_fact():
    """「组织通讯录仅管理员可查」是陈述，不能被事实门禁当成查人问题"""
    assert rb._is_person_fact_question("> 组织通讯录仅管理员可查；以上为公开网络信息") is False
    assert rb._is_person_fact_question("窦凯的工号是多少") is True


def test_whole_org_count(monkeypatch):
    """整个集团人数用部门 memberCount 汇总，且领导类问题不能走人数统计"""
    async def fake_children(dept_id):
        return {
            "1": [{"deptId": "100", "name": "创通易购"}, {"deptId": "200", "name": "编外人员"}],
            "100": [{"deptId": "101", "name": "董办"}, {"deptId": "102", "name": "运营中心"}],
        }.get(str(dept_id), [])

    async def fake_count(dept_id):
        return {"100": 500, "200": 30, "101": 19, "102": 286}.get(str(dept_id))

    monkeypatch.setattr(rb, "_dept_children", fake_children)
    monkeypatch.setattr(rb, "_dept_member_count", fake_count)
    answer = run(rb.maybe_answer_whole_org("c", "邹京龙", "整个集团有多少人 分别是谁", _deadline()))
    assert answer and "530 人" in answer and "董办（19 人）" in answer
    assert run(rb.maybe_answer_whole_org(
        "c", "邹京龙", "整个集团最大的领导是谁", _deadline())) is None


def test_role_alias_retry_and_assistant_filter(monkeypatch):
    """英文职位查不到时用中文职务兜底，并过滤「董事长助理」等辅助岗"""
    async def fake_dws(args, *a, **kw):
        query = args[args.index("--query") + 1]
        if query == "董事长":
            return {"data": [
                {"name": "Naomi(彭传爽)", "title": "<red>董事长</red>助理", "deptName": "董办"},
                {"name": "Kevin(窦凯)", "title": "<red>董事长</red>", "deptName": "董办"},
            ]}
        return {"data": []}

    monkeypatch.setattr(directory_tools, "run_dws_json", fake_dws)
    answer = run(directory_tools._tool_search_contact({"role": "CEO"}, ADMIN_CTX))
    assert "窦凯" in answer and "助理" not in answer
    assert "职位为「董事长」" in answer


def test_proxy_chat_skips_redpacket(monkeypatch):
    """代聊模式：红包卡片不回复，普通文本照常入队"""
    monkeypatch.setattr(rb, "PROXY_CHAT", True)
    monkeypatch.setattr(rb, "_bound_group", "g1")
    ok, _ = rb.fast_path_ok(
        {"event_id": "rp-1", "sender": "赖福彬", "content": "[红包]恭喜发财"})
    assert ok is False
    ok2, question = rb.fast_path_ok(
        {"event_id": "rp-2", "sender": "赖福彬", "content": "今天吃什么"})
    assert ok2 is True and question == "今天吃什么"


def test_compound_question_keeps_rest():
    """一条消息多个诉求：只答「谁没说话」不能吞掉其余问题"""
    question = "查下我主管是谁，还有我们组今天谁没说话，另外把11月绩效文档找出来"
    rest = rb._clauses_after(question, rb.UNSPOKEN_QUERY_RE)
    assert "主管" in rest and "绩效文档" in rest and "没说话" not in rest
