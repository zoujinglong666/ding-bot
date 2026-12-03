# -*- coding: utf-8 -*-
"""LangChain / LangGraph 增量改造：开关、回落、多模态、写网关与图编排。"""
import asyncio
import json
import os
import sys
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.outbox import Outbox  # noqa: E402
from langchain_bridge import chains as lc_chains  # noqa: E402
from langchain_bridge import config as lc_config  # noqa: E402
from langchain_bridge.callbacks import TraceCallbackHandler  # noqa: E402
from langchain_bridge.llm import _to_lc_messages  # noqa: E402
from langchain_bridge.tools import build_read_tools  # noqa: E402
from v2_build_flow import make_recorded_providers  # noqa: E402
from v2_task_state import TaskStore  # noqa: E402

FIXTURE = json.load(open(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "evals", "fixtures", "build_flow.json"), encoding="utf-8"))["success"]
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
FIRST_Q = "查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。"
FOLLOW_Q = "把对应的提交也带上。"


def run(coro):
    return asyncio.run(coro)


def test_flags_are_opt_in(monkeypatch):
    monkeypatch.setenv("LANGCHAIN_ENABLED", "0")
    monkeypatch.setenv("LANGCHAIN_CHAINS", "intent,vision")
    monkeypatch.setenv("LANGGRAPH_FLOWS", "v2_build")
    assert lc_config.chain_enabled("intent") is False
    assert lc_config.flow_enabled("v2_build") is False

    monkeypatch.setenv("LANGCHAIN_ENABLED", "true")
    assert lc_config.chain_enabled("intent") is True
    assert lc_config.chain_enabled("answer") is False
    assert lc_config.flow_enabled("v2_build") is True
    assert lc_config.flow_enabled("answer_react") is False


def test_invoke_named_disabled_returns_none(monkeypatch):
    monkeypatch.delenv("LANGCHAIN_ENABLED", raising=False)

    async def should_not_run(**kwargs):
        raise AssertionError("关闭开关时不应调用模型")

    monkeypatch.setattr(lc_chains, "invoke_text", should_not_run)
    assert run(lc_chains.invoke_named("intent", user="hello")) is None


def test_invoke_named_uses_chain_defaults_and_overrides(monkeypatch):
    captured = {}

    async def fake_invoke_text(**kwargs):
        captured.update(kwargs)
        return "chain-result"

    monkeypatch.setattr(lc_chains, "chain_enabled", lambda name: True)
    monkeypatch.setattr(lc_chains, "invoke_text", fake_invoke_text)
    result = run(lc_chains.invoke_named(
        "intent", system="S", user="U", timeout=9, temperature=0.6))

    assert result == "chain-result"
    assert captured["system"] == "S" and captured["user"] == "U"
    assert captured["timeout"] == 9
    assert captured["temperature"] == 0.6
    assert captured["max_tokens"] == 500
    assert captured["callbacks"] is None


def test_langchain_text_falls_back_when_chain_errors(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("chain down")

    monkeypatch.setattr(rb, "invoke_named", boom)
    monkeypatch.setattr(rb, "tracing_enabled", lambda: False)
    assert run(rb._langchain_text("answer", user="hello")) is None


def test_route_intent_uses_chain_result(monkeypatch):
    question = "langchain 路由测试问题"
    rb.CACHE._data.pop(("route", "lc-chain-chat", "", question.strip().lower()), None)
    monkeypatch.setattr(rb, "_model_blocked", lambda: False)

    async def fake(name, *, system="", user="", messages=None, timeout=30.0, **kwargs):
        assert name == "route" and user.endswith(question)
        return json.dumps({"choice": "tool", "confidence": 0.88}, ensure_ascii=False)

    monkeypatch.setattr(rb, "invoke_named", fake)
    monkeypatch.setattr(rb, "tracing_enabled", lambda: False)
    assert run(rb.route_intent("lc-chain-chat", question)) == ("tool", 0.88)
    rb.CACHE._data.pop(("route", "lc-chain-chat", "", question.strip().lower()), None)


def test_vision_content_is_not_stringified():
    content = [
        {"type": "text", "text": "描述图片"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]
    messages = _to_lc_messages([{"role": "user", "content": content}], "", "")
    assert len(messages) == 1
    assert messages[0].content == content


def test_callback_handler_emits_trace_events():
    events = []
    handler = TraceCallbackHandler(lambda key, value: events.append((key, value)))
    handler.on_chain_start({"name": "intent"}, {})
    handler.on_llm_start({}, ["prompt"])
    handler.on_llm_end(SimpleNamespace(
        llm_output={"token_usage": {"prompt_tokens": 7, "completion_tokens": 5}}))

    keys = [key for key, _ in events]
    assert "lc_chain_start" in keys and "lc_llm_calls" in keys and "lc_tokens" in keys
    tokens = dict(events)["lc_tokens"]
    assert tokens == {"prompt": 7, "completion": 5}


def test_read_tools_never_expose_write_tools():
    called = []

    async def runner(name, args):
        called.append((name, args))
        return "ok"

    tools = build_read_tools({
        "search_chat": {"desc": "搜索群消息"},
        "send_dm": {"desc": "私聊"},
        "trigger_build": {"desc": "触发构建"},
    }, runner)
    assert [tool.name for tool in tools] == ["search_chat"]
    assert run(tools[0].ainvoke({"args": {"query": "构建"}})) == "ok"
    assert called == [("search_chat", {"query": "构建"})]


def setup_v2_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(rb, "OUTBOX", Outbox(str(tmp_path / "outbox.sqlite")))
    monkeypatch.setattr(
        rb, "default_read_providers",
        lambda: make_recorded_providers(FIXTURE, now=NOW))

    async def fake_send_dm(args, ctx):
        return "已私聊发送成功"

    monkeypatch.setattr(rb, "_tool_send_dm", fake_send_dm)
    monkeypatch.setattr(rb, "v2_task_store", TaskStore(ttl_seconds=3600))
    monkeypatch.setattr(rb, "V2_TASK_FLOW_ENABLED", True)


def test_v2_build_entry_uses_langgraph_when_enabled(monkeypatch, tmp_path):
    setup_v2_entry(monkeypatch, tmp_path)
    monkeypatch.setattr(rb, "flow_enabled", lambda name: True)
    calls = []

    async def fake_graph(*, payload, with_followup, start_fn, follow_fn, thread_id):
        calls.append(thread_id)
        if with_followup:
            return {"follow_result": await follow_fn(payload)}
        return {"first_result": await start_fn(payload)}

    monkeypatch.setattr(rb, "run_v2_build_graph", fake_graph)
    first = run(rb.maybe_handle_v2_build_task("g1", "邹京龙", "u1", FIRST_Q, True))
    follow = run(rb.maybe_handle_v2_build_task("g1", "邹京龙", "u1", FOLLOW_Q, True))
    assert len(calls) == 2
    assert "已私聊发送成功" in first and "已私聊补充提交" in follow


def test_v2_build_entry_falls_back_when_graph_fails(monkeypatch, tmp_path):
    setup_v2_entry(monkeypatch, tmp_path)
    monkeypatch.setattr(rb, "flow_enabled", lambda name: True)

    async def boom(**kwargs):
        raise RuntimeError("graph down")

    monkeypatch.setattr(rb, "run_v2_build_graph", boom)
    answer = run(rb.maybe_handle_v2_build_task("g1", "邹京龙", "u1", FIRST_Q, True))
    assert answer and "已私聊发送成功" in answer


def test_v2_build_graph_runs_start_and_optional_followup():
    from langchain_bridge.graphs import build_v2_build_graph

    calls = []

    async def start_fn(payload):
        calls.append("start")
        return SimpleNamespace(status="S", group_reply="开始")

    async def follow_fn(payload):
        calls.append("follow")
        return SimpleNamespace(status="F", group_reply="补充")

    graph = build_v2_build_graph(start_fn, follow_fn, with_checkpointer=False)
    state = run(graph.ainvoke({"payload": {"q": "x"}, "with_followup": False}))
    assert state["first_result"].group_reply == "开始"
    assert "follow_result" not in state
    assert calls == ["start"]

    state = run(graph.ainvoke({"payload": {"q": "x"}, "with_followup": True}))
    assert state["follow_result"].group_reply == "补充"
    assert calls == ["start", "follow"]
