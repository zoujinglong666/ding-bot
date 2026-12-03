# -*- coding: utf-8 -*-
"""批量头像：触发判断与提示词由模型给出，代码只执行。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb  # noqa: E402

ROSTER = ("本群「测试」，群主 叶智强，成员 2 人：\n"
          "Carter（邹京龙）（普通成员）、Soren（叶智强）（群主）")


def test_batch_avatar_uses_model_prompts(monkeypatch):
    monkeypatch.setattr(rb, "V2_MULTI_IMAGE_ENABLED", True)

    async def fake_members(args, ctx):
        return ROSTER

    async def fake_llm(kind, messages=None, **kwargs):
        return ('{"prompts":["Anime avatar for Zou, decision maker, bright minimal, no text",'
                '"Anime avatar for Ye, group owner, bright minimal, no text"]}')

    monkeypatch.setattr(rb, "_tool_list_group_members", fake_members)
    monkeypatch.setattr(rb, "_langchain_text", fake_llm)
    rb.histories.clear()
    rb.histories[("g1", "u1")] = [
        ("问：我的性格画像", "性格画像：决策者"),
    ]
    task = asyncio.run(rb.maybe_answer_batch_avatar(
        "g1", "u1", "根据刚刚提供的性格画像 给每个人绘一张动漫照"))
    assert task and rb.IMAGE_BATCH_TAG in task
    assert task.count("Anime avatar") == 2
    rb.histories.clear()


def test_batch_avatar_not_triggered_when_model_returns_empty(monkeypatch):
    monkeypatch.setattr(rb, "V2_MULTI_IMAGE_ENABLED", True)

    async def fake_members(args, ctx):
        return ROSTER

    async def fake_llm(kind, messages=None, **kwargs):
        return '{"prompts":[]}'

    monkeypatch.setattr(rb, "_tool_list_group_members", fake_members)
    monkeypatch.setattr(rb, "_langchain_text", fake_llm)
    rb.histories.clear()
    assert asyncio.run(rb.maybe_answer_batch_avatar("g1", "u1", "今天天气不错")) is None


def test_batch_handler_sends_each_image(monkeypatch):
    sent = []

    async def fake_generate(prompt, timeout=None):
        return f"https://img.example/{len(sent)}.png"

    async def fake_reply(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "generate_image", fake_generate)
    monkeypatch.setattr(rb, "send_reply", fake_reply)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)
    answer = (rb.IMAGE_BATCH_TAG
              + " Anime avatar for Zou || Anime avatar for Ye")
    handled, final = asyncio.run(rb.handle_batch_image_answer(
        "g1", "u1", "给每个人绘动漫照", answer, 9999999999))
    assert handled is True
    assert "成员1" in final and "成员2" in final
    assert len(sent) == 2
