# -*- coding: utf-8 -*-
"""Plan-and-Solve：多问题拆成子任务逐个处理，再按原顺序汇总。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import agent_intent as ai
import reply_bot as rb


def run(coro):
    return asyncio.run(coro)


def test_normalize_intent_keeps_subtasks():
    out = ai._normalize_intent_result({
        "intent": "multi_task",
        "slots": {"subtasks": ["解释量子计算原理", "预测科技趋势", "画一幅未来城市"]},
    }, {"intent": "general", "slots": {}}, "请回答以上问题")
    assert out["intent"] == "multi_task"
    assert out["slots"]["subtasks"] == ["解释量子计算原理", "预测科技趋势", "画一幅未来城市"]


def test_multi_task_handler_solves_in_order(monkeypatch):
    sent = []
    seen = []

    async def fake_answer(chat_id, sender, question, sender_id="", deadline=None, **kwargs):
        seen.append(question)
        return f"答案：{question}", False

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "answer_with_tools", fake_answer)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    intent = {"intent": "multi_task", "slots": {
        "subtasks": ["问题一：股市", "问题二：量子计算", "问题三：科技趋势"]}}
    handled = run(rb.maybe_answer_multi_task(
        "g1", "邹京龙", "u1", "请回答以上问题", intent, time.monotonic() + 200, True))
    assert handled is True
    assert seen == ["问题一：股市", "问题二：量子计算", "问题三：科技趋势"]
    assert len(sent) == 5  # 确认 + 3 条逐题答案 + 完成确认
    assert sent[0].startswith("收到")
    assert "答案：问题一：股市" in sent[1]
    assert "答案：问题二：量子计算" in sent[2]
    assert "答案：问题三：科技趋势" in sent[3]
    assert "已按原顺序回答完" in sent[4]


def test_multi_task_handler_keeps_image_subtask(monkeypatch):
    sent = []

    async def fake_answer(chat_id, sender, question, sender_id="", deadline=None, **kwargs):
        if "画" in question:
            return f"这是说明。\n{rb.IMAGE_TAG} futuristic city\n补充文字。", False
        return f"答案：{question}", False

    async def fake_generate(prompt, timeout=None):
        assert prompt == "futuristic city"
        return "https://img.example/city.png"

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "answer_with_tools", fake_answer)
    monkeypatch.setattr(rb, "generate_image", fake_generate)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    intent = {"intent": "multi_task", "slots": {
        "subtasks": ["解释量子计算", "画一幅未来城市"]}}
    handled = run(rb.maybe_answer_multi_task(
        "g1", "邹京龙", "u1", "请回答以上问题", intent, time.monotonic() + 200, True))
    assert handled is True
    assert "这是说明。" in sent[2]
    assert "![图片](https://img.example/city.png)" in sent[2]
    assert "补充文字。" in sent[2]
