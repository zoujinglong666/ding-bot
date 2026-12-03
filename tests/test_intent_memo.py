# -*- coding: utf-8 -*-
"""意图识别决策缓存：相同问题短时内不重复调用模型。"""
import asyncio
import json
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402


def test_intent_memo_avoids_second_model_call(monkeypatch):
    calls = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        content = json.dumps({
            "intent": "general", "confidence": 0.9,
            "goal": "测试", "answer_shape": "text", "slots": {},
        }, ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=content))])

    monkeypatch.setattr(rb.ai_client.chat.completions, "create", fake_create)
    monkeypatch.setattr(rb, "_model_blocked", lambda: False)
    question = f"测试意图缓存 {time.time_ns()}"
    first = asyncio.run(rb.classify_intent_llm(question, "tester", "memo-user"))
    second = asyncio.run(rb.classify_intent_llm(question, "tester", "memo-user"))
    assert len(calls) == 1
    assert first["intent"] == second["intent"] == "general"
    assert second["source"].startswith("llm")


def test_model_intent_is_not_overridden_by_rules(monkeypatch):
    question = "去网上查一下测试意图覆盖规则"

    async def fake_chain(name, *, system="", user="", messages=None,
                         timeout=30.0, **kwargs):
        return json.dumps({
            "intent": "general", "confidence": 0.93, "goal": "测试模型裁决",
            "answer_shape": "text", "slots": {}, "need_clarify": False,
        }, ensure_ascii=False)

    monkeypatch.setattr(rb, "_langchain_text", fake_chain)
    monkeypatch.setattr(rb, "_model_blocked", lambda: False)
    result = asyncio.run(rb.classify_intent_llm(question, "tester", "no-override"))
    assert result["intent"] == "general"
    assert result["source"].startswith("llm")
    assert "+web" not in result["source"]
    assert "rule-override" not in result["source"]


def test_fallback_result_is_not_cached(monkeypatch):
    calls = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("模型不可用")

    monkeypatch.setattr(rb.ai_client.chat.completions, "create", fake_create)
    monkeypatch.setattr(rb, "_model_blocked", lambda: False)
    question = f"测试兜底不缓存 {time.time_ns()}"
    first = asyncio.run(rb.classify_intent_llm(question, "tester", "memo-user2"))
    second = asyncio.run(rb.classify_intent_llm(question, "tester", "memo-user2"))
    assert len(calls) == 2
    assert first["source"] == second["source"] == "rule-fallback"
