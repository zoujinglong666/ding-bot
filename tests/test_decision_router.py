# -*- coding: utf-8 -*-
"""工具决策层（借鉴 Octop Decision Middleware）离线用例。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb
import pytest


@pytest.fixture(autouse=True)
def _clear_decision_memo():
    rb._DECISION_MEMO.clear()
    rb._model_block_until = 0.0
    yield
    rb._DECISION_MEMO.clear()
    rb._model_block_until = 0.0


def run(coro):
    return asyncio.run(coro)


def test_lexical_shortlist_prefers_relevant_tool():
    names = ["search_web", "trigger_build", "jenkins_log", "read_doc", "memory_search"]
    assert "trigger_build" in rb._lexical_shortlist("帮我跑一下流水线", names)
    assert "jenkins_log" in rb._lexical_shortlist("看下构建日志报错", names)
    assert "read_doc" in rb._lexical_shortlist("查一下接口文档", names)
    assert "memory_search" in rb._lexical_shortlist("上次约定的接口格式是什么", names)


def test_lexical_no_hit_returns_empty():
    assert rb._lexical_shortlist("今天心情不错", ["trigger_build", "jenkins_log"]) == []


def test_decision_filters_scope_and_keeps_non_scope(monkeypatch):
    async def fake_choice(question, names):
        return {"trigger_build": 0.93}

    monkeypatch.setattr(rb, "_tool_choice_llm", fake_choice)
    allowed = run(rb.decide_planner_tools("Jenkins 构建一下", True))
    assert allowed is not None
    assert "trigger_build" in allowed
    assert "search_web" not in allowed and "jenkins_log" not in allowed
    # 非高频工具不参与裁剪，始终保留
    assert "send_dm" in allowed and "read_sheet" in allowed


def test_decision_fail_open_when_all_low(monkeypatch):
    async def fake_choice(question, names):
        return {"search_web": 0.2}

    monkeypatch.setattr(rb, "_tool_choice_llm", fake_choice)
    assert run(rb.decide_planner_tools("Jenkins 构建一下", True)) is None


def test_decision_fail_open_when_service_unavailable(monkeypatch):
    async def no_choice(question, names):
        return {}

    monkeypatch.setattr(rb, "_tool_choice_llm", no_choice)
    assert run(rb.decide_planner_tools("Jenkins 构建一下", True)) is None


def test_tool_choice_parses_backticks_and_case(monkeypatch):
    class FakeMsg:
        content = '```json\n{"tool":"`Jenkins_Log`","confidence":0.88}\n```'

    class FakeChoice:
        message = FakeMsg()

    class FakeResp:
        choices = [FakeChoice()]

    class FakeCompletions:
        async def create(self, **kwargs):
            return FakeResp()

    class FakeChat:
        completions = FakeCompletions()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(rb, "ai_client", FakeClient())
    assert run(rb._tool_choice_llm("看下日志", ["jenkins_log", "search_web"])) == \
        {"jenkins_log": 0.88}


def test_429_sets_cooldown_and_skips_decision():
    err = Exception("Error code: 429 - You've reached the API rate limit")
    assert rb._is_rate_limit(err) is True
    rb._note_model_error(err)
    assert rb._model_blocked() is True
    assert run(rb.decide_planner_tools("Jenkins 构建一下", True)) is None


def test_intent_falls_back_when_model_blocked():
    rb._model_block_until = time.time() + 60
    result = run(rb.classify_intent_llm("帮我构建"))
    assert result.get("source") == "rate-limit"


def test_planner_catalog_respects_allowed_set():
    text = rb._planner_catalog(True, {"send_dm", "read_sheet"})
    assert "- read_sheet:" in text and "- send_dm:" not in text  # 写操作不进初始计划
    assert "- search_web:" not in text
    full = rb._planner_catalog(True)
    assert "- search_web:" in full and "- send_dm:" not in full


def test_multi_step_router_keeps_both_observations(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    client = MagicMock()
    resp = MagicMock()
    resp.choices[0].message.content = (
        '{"tools":[{"tool":"jenkins_log","confidence":0.95},'
        '{"tool":"search_web","confidence":0.91},{"tool":"unlisted","confidence":1}]}')
    client.chat.completions.create = AsyncMock(return_value=resp)
    monkeypatch.setattr(rb, "ai_client", client)
    allowed = run(rb.decide_planner_tools("先看构建日志，再上网搜索报错原因", True))
    assert allowed is not None
    assert {"jenkins_log", "search_web"} <= allowed
    assert "unlisted" not in allowed
