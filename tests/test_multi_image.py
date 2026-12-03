# -*- coding: utf-8 -*-
"""图片生成由意图模型给 prompts，确定性代码只执行 + 安全拦截。"""
import asyncio
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import agent_intent as ai
import reply_bot as rb


def run(coro):
    return asyncio.run(coro)


def test_split_image_answer_keeps_text_before_and_after_tag():
    text = (f"1. 全球股市波动原因...\n2. 量子计算原理...\n"
            f"{rb.IMAGE_TAG} futuristic city skyline\n"
            f"3. 未来五年科技趋势...")
    before, prompt, after = rb._split_image_answer(text)
    assert "全球股市" in before and "量子计算" in before
    assert prompt == "futuristic city skyline"
    assert "科技趋势" in after


def test_normalize_intent_keeps_prompt_array():
    out = ai._normalize_intent_result({
        "intent": "image_gen",
        "slots": {"count": "2", "prompts": ["prompt one", "prompt two"]},
    }, {"intent": "general", "slots": {}}, "发2张美女养眼的图片")
    assert out["intent"] == "image_gen"
    assert out["slots"]["prompts"] == ["prompt one", "prompt two"]
    assert out["slots"]["count"] == "2"


def test_image_intent_handler_uses_model_prompts_verbatim(monkeypatch):
    prompts_seen = []
    sent = []

    async def fake_generate(prompt, timeout=None):
        prompts_seen.append(prompt)
        return f"https://img.example/{len(prompts_seen)}.png"

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "generate_image", fake_generate)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    model_prompts = [
        "Elegant woman, soft morning light, shallow depth of field, no text",
        "Elegant woman, warm backlight, different angle, no text",
    ]
    intent = {"intent": "image_gen", "slots": {"count": "2", "prompts": model_prompts}}
    handled = run(rb.maybe_answer_image_intent(
        "g1", "邹京龙", "眼睛有点累 发2张美女养眼的图片", intent, time.monotonic() + 120))
    assert handled is True
    assert prompts_seen == model_prompts
    assert len(sent) == 2
    assert "![图片1](https://img.example/1.png)" in sent[1]
    assert "![图片2](https://img.example/2.png)" in sent[1]
    assert not re.search(r"(?m)^\s*\d+\.\s", sent[1])


def test_unsafe_image_prompt_is_refused(monkeypatch):
    called = []
    sent = []

    async def fake_generate(prompt, timeout=None):
        called.append(prompt)
        return "https://img.example/x.png"

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "generate_image", fake_generate)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    intent = {"intent": "image_gen",
              "slots": {"prompts": ["nude portrait, explicit"]}}
    handled = run(rb.maybe_answer_image_intent(
        "g1", "邹京龙", "画一张性感图片", intent, time.monotonic() + 60))
    assert handled is True
    assert called == []
    assert any("不适宜" in msg for msg in sent)
