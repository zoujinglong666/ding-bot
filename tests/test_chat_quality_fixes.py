# -*- coding: utf-8 -*-
"""针对日志里「不如其他机器人」的质量回归：缓存、上下文、群聊统计。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from chat_analytics_tools import (  # noqa: E402
    extract_correction_hint, render_outsider_ranking,
)

ROSTER = ("本群「创通前端小分队」，群主 叶智强，成员 4 人，机器人 4 个：\n"
          "Carter（邹京龙）（普通成员）、Soren（叶智强）（群主）、"
          "Felix（赖福彬）（普通成员）、Cole（梁家存）（普通成员）\n"
          "机器人：AI小钉、biubiubiu、智能小助手")
CHAT = ("最近消息共 200 条。以下是原始消息：\n"
        "- 时间：2026-12-02 20:51｜发言人：邹京龙｜原文：@陈潘 中了苟富贵勿相忘\n"
        "- 时间：2026-12-02 20:52｜发言人：赖福彬｜原文：陈潘先生怎么看\n"
        "- 时间：2026-12-02 20:53｜发言人：叶智强｜原文：赖福彬你处理一下\n")


def test_roleplay_question_is_not_person_fact():
    question = "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁"
    assert rb._is_person_fact_question(question) is False
    assert rb._is_person_fact_question("张永帅是谁") is True
    answer = rb.maybe_answer_roleplay_compare(question)
    assert answer and "biubiubiu" in answer and "角色扮演" in answer
    assert "令狐冲" not in answer and "方证大师" not in answer
    assert "通讯录" not in answer and "查不到" not in answer
    assert rb.maybe_answer_roleplay_compare("今天天气不错") is None


def test_roleplay_fallback_does_not_hardcode_scenario():
    question = ("你和biubiubiu两个谁强 ，如果现在这里是五代十国 "
                "你们两个分别是哪个国家 要说为什么")
    assert rb._is_person_fact_question(question) is False
    answer = rb.maybe_answer_roleplay_compare(question)
    assert answer and "五代十国" not in answer
    assert "后周" not in answer and "吴越" not in answer
    assert "biubiubiu" in answer and "角色扮演" in answer
    assert "通讯录" not in answer and "查不到" not in answer


def test_roleplay_answer_uses_model_intent(monkeypatch):
    question = ("你和biubiubiu两个谁强 ，如果现在这里是五代十国 "
                "你们两个分别是哪个国家 要说为什么")
    expected = "按五代十国设定临时生成：后梁 / 后唐（纯属角色扮演）"
    key = ("roleplay", question.strip().lower())
    rb.CACHE._data.pop(key, None)

    async def fake_chain(name, *, system="", user="", messages=None,
                         timeout=30.0, **kwargs):
        assert name == "roleplay" and "五代十国" in user and "设定" in system
        return expected

    monkeypatch.setattr(rb, "_model_blocked", lambda: False)
    monkeypatch.setattr(rb, "_langchain_text", fake_chain)
    assert asyncio.run(rb.answer_roleplay_compare(question)) == expected
    rb.CACHE._data.pop(key, None)


def test_roleplay_answer_falls_back_when_model_fails(monkeypatch):
    question = "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁"
    key = ("roleplay", question.strip().lower())
    rb.CACHE._data.pop(key, None)

    async def boom(*args, **kwargs):
        raise RuntimeError("offline")

    async def fake_create(**kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(rb, "_model_blocked", lambda: False)
    monkeypatch.setattr(rb, "_langchain_text", boom)
    monkeypatch.setattr(rb.ai_client.chat.completions, "create", fake_create)
    answer = asyncio.run(rb.answer_roleplay_compare(question))
    assert answer == rb.maybe_answer_roleplay_compare(question)
    rb.CACHE._data.pop(key, None)


def test_cache_rejects_negative_and_fallback_answers():
    assert rb._should_cache_answer("已查到Jenkins构建#12失败", {"source": "llm"}) is True
    assert rb._should_cache_answer("这个问题需要先查通讯录或档案，但这次没有拿到可用的真实数据，我不能凭空猜测",
                                   {"source": "llm"}) is False
    assert rb._should_cache_answer("今天天气不错", {"source": "rule-fallback"}) is False
    assert rb._should_cache_answer("今天天气不错", {"source": "rate-limit"}) is False
    assert rb._should_cache_answer("（来自缓存）旧答案", {"source": "llm"}) is False


def test_history_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(rb, "HISTORY_FILE", str(tmp_path / "histories.json"))
    rb.histories.clear()
    rb.record_history("g1", "主人 问：根据群聊天记录觉得群主是什么性格的人",
                      "性格画像：决策者与甩手掌柜", "u1")
    rb.histories.clear()
    rb.load_histories()
    ctx = rb._recent_context("g1", "u1")
    assert "性格画像" in ctx
    rb.histories.clear()


def test_outsider_ranking_excludes_members_and_marks_sample():
    answer = render_outsider_ranking(ROSTER, CHAT)
    assert "陈潘" in answer and "2 次" in answer
    assert "赖福彬" not in answer
    assert "抽样" in answer and "3 / 200 条样本" in answer
    assert "没有群外真人" not in answer


def test_correction_hint_and_followup_routing(tmp_path, monkeypatch):
    assert extract_correction_hint("你放屁 陈潘不是吗") == "陈潘"
    monkeypatch.setattr(rb, "HISTORY_FILE", str(tmp_path / "histories.json"))

    async def fake_members(args, ctx):
        return ROSTER

    async def fake_chat(args, ctx):
        return CHAT

    monkeypatch.setattr(rb, "_tool_list_group_members", fake_members)
    monkeypatch.setattr(rb, "_tool_search_chat", fake_chat)
    rb.histories.clear()
    rb.record_history("g1", "主人 问：群里最多被提及的外人是谁", "旧回答", "u1")
    answer = asyncio.run(rb.maybe_answer_mentioned_outsider(
        "g1", "u1", "[引用 ] 旧回答\n你放屁 陈潘不是吗"))
    assert answer and "陈潘" in answer
    assert "上一轮的人员名单" not in answer
    rb.histories.clear()


def test_multi_day_itinerary_detects_missing_days():
    question = "先推荐三个旅行城市，然后我选第二个，你继续做三天行程。"
    assert rb._missing_days(question, "") == (3, [1, 2, 3])
    assert rb._missing_days(question, "Day 1: 古城\n**") == (3, [2, 3])
    assert rb._missing_days(question, "Day 1: A\nDay 2: B\nDay 3: C") == (3, [])
    assert rb._missing_days(question, "第一天：A\n第二天：B\n第三天：C") == (3, [])
    # 询问型问题不该触发补全
    assert rb._missing_days("三天行程多少钱", "Day 1: A") == (0, [])


def test_multi_day_itinerary_completes_via_model(monkeypatch):
    question = "先推荐三个旅行城市，然后我选第二个，你继续做三天行程。"
    completed = ("推荐：1.厦门 2.大理 3.泉州\n你选第2个=大理\n"
                 "Day 1：古城\nDay 2：洱海\nDay 3：苍山")
    calls = []

    async def fake_text(name, *, system="", user="", **kwargs):
        calls.append((name, system, user))
        return completed

    monkeypatch.setattr(rb, "_langchain_text", fake_text)
    answer = asyncio.run(rb._ensure_full_itinerary(
        question, "推荐：1.厦门 2.大理 3.泉州\n**Day 1：古城**\n- 上午：到达",
        deadline=None))
    assert "Day 2" in answer and "Day 3" in answer
    assert len(calls) == 1
    assert "写满第 1 到第 3 天" in calls[0][2]


def test_multi_day_itinerary_keeps_answer_when_completion_fails(monkeypatch):
    question = "你继续做三天行程"
    original = "推荐：1.厦门 2.大理 3.泉州\n**Day 1：古城**"

    async def fake_text(name, **kwargs):
        return ""

    async def fake_create(**kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(rb, "_langchain_text", fake_text)
    monkeypatch.setattr(rb.ai_client.chat.completions, "create", fake_create)
    answer = asyncio.run(rb._ensure_full_itinerary(question, original, deadline=None))
    assert answer == original
