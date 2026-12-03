# -*- coding: utf-8 -*-
"""TaskSpec 与策略路由的契约测试。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.policies import Policy  # noqa: E402
from agent_core.router import PolicyRouter  # noqa: E402
from agent_core.spec import TaskSpec  # noqa: E402


class _StubPolicy(Policy):
    def __init__(self, name, hit, answer):
        self.name = name
        self.hit = hit
        self.answer = answer
        self.calls = []

    def match(self, question, ctx):
        return TaskSpec(intent=self.name, question=question) if self.hit else None

    async def handle(self, spec, ctx):
        self.calls.append(spec)
        return self.answer


def test_model_intent_gates_rule_fast_paths():
    model = {"source": "llm", "intent": "chitchat"}
    fallback = {"source": "rule-fallback", "intent": "chitchat"}
    assert rb._model_allows_fast_path("build", model) is False
    assert rb._model_allows_fast_path("product_link", model) is False
    assert rb._model_allows_fast_path("build", fallback) is True
    assert rb._model_allows_fast_path("build", None) is True


def test_task_spec_as_dict():
    spec = TaskSpec(intent="build_troubleshoot", question="q", object_ref={"number": "142"})
    data = spec.as_dict()
    assert data["intent"] == "build_troubleshoot"
    assert data["object_ref"]["number"] == "142"
    assert data["forbidden_actions"] == []


def test_router_first_match_wins():
    first = _StubPolicy("first", True, "answer-1")
    second = _StubPolicy("second", True, "answer-2")
    router = PolicyRouter([first, second], object())
    answer, spec = asyncio.run(router.handle("c", "u", "uid", "q", True))
    assert answer == "answer-1" and spec.intent == "first"
    assert second.calls == []


def test_router_unmatched_falls_back():
    stub = _StubPolicy("stub", False, "never")
    answer, spec = asyncio.run(PolicyRouter([stub], object()).handle(
        "c", "u", "uid", "q", False))
    assert answer is None and spec is None


def test_reply_bot_policy_entrypoint(monkeypatch):
    calls = []

    async def fake_answer(question):
        calls.append(question)
        return "按笑傲江湖设定临时生成：令狐冲 / 任我行"

    monkeypatch.setattr(rb, "answer_roleplay_compare", fake_answer)
    monkeypatch.setattr(rb, "V2_POLICY_ROUTER_ENABLED", True)
    answer, tag = asyncio.run(rb.maybe_handle_policies(
        "c", "主人", "u1", "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁", True))
    assert tag == "roleplay" and answer == "按笑傲江湖设定临时生成：令狐冲 / 任我行"

    monkeypatch.setattr(rb, "V2_POLICY_ROUTER_ENABLED", False)
    answer2, tag2 = asyncio.run(rb.maybe_handle_policies(
        "c", "主人", "u1", "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁", True))
    assert tag2 == "ROLEPLAY" and answer2 == answer
    assert len(calls) == 2


def test_reply_bot_policy_entrypoint_five_dynasties(monkeypatch):
    expected = "按五代十国设定临时生成：后梁 / 后唐"

    async def fake_answer(question):
        assert "五代十国" in question
        return expected

    monkeypatch.setattr(rb, "answer_roleplay_compare", fake_answer)
    monkeypatch.setattr(rb, "V2_POLICY_ROUTER_ENABLED", True)
    question = ("你和biubiubiu两个谁强 ，如果现在这里是五代十国 "
                "你们两个分别是哪个国家 要说为什么")
    answer, tag = asyncio.run(rb.maybe_handle_policies(
        "c", "主人", "u1", question, True))
    assert tag == "roleplay" and answer == expected


def test_handle_event_passes_model_intent_to_policies(monkeypatch):
    """模型意图先于策略快路径，并作为语义裁决传入策略。"""
    sent = []
    question = ("你和biubiubiu两个谁强 ，如果现在这里是五代十国 "
                "你们两个分别是哪个国家 要说为什么")
    decision = {"source": "llm", "intent": "chitchat", "confidence": 0.92,
                "slots": {}, "need_clarify": False}

    async def fake_proxy(*args, **kwargs):
        return False

    async def fake_none(*args, **kwargs):
        return None

    async def fake_intent(*args, **kwargs):
        return dict(decision)

    async def fake_policies(chat_id, sender, sender_id, q, admin, intent_decision=None):
        assert intent_decision and intent_decision["intent"] == "chitchat"
        return "角色扮演回答", "roleplay"

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "_bound_group", None)
    monkeypatch.setattr(rb, "maybe_handle_proxy_command", fake_proxy)
    monkeypatch.setattr(rb, "maybe_answer_product_link", fake_none)
    monkeypatch.setattr(rb, "maybe_answer_group_owner", fake_none)
    monkeypatch.setattr(rb, "classify_intent_llm", fake_intent)
    monkeypatch.setattr(rb, "maybe_handle_policies", fake_policies)
    monkeypatch.setattr(rb, "send_reply", fake_send)
    monkeypatch.setattr(rb, "record_history", lambda *args, **kwargs: None)

    asyncio.run(rb._handle_event_impl(
        {"conversation_id": "cid-roleplay", "sender": "邹京龙",
         "sender_open_dingtalk_id": "u1"}, question))

    assert sent == ["角色扮演回答"]
