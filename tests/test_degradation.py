# -*- coding: utf-8 -*-
"""429 三级降级与标准话术。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402


def run(coro):
    return asyncio.run(coro)


def test_rate_limit_l1_cache_hit():
    key = ("faq", "c", "u1", True, "已缓存的问题")
    rb.CACHE.set(key, "缓存答案", 60)
    answer = run(rb.rate_limit_fallback("c", "主人", "已缓存的问题", "u1", True))
    assert "缓存答案" in answer and "来自缓存" in answer


def test_rate_limit_l2_roleplay_and_other_bot():
    roleplay = run(rb.rate_limit_fallback(
        "c", "主人", "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁", "u1", True))
    assert "biubiubiu" in roleplay and "角色扮演" in roleplay

    other = run(rb.rate_limit_fallback(
        "c", "主人", "biubiubiu内力深厚 他之前用的什么模型", "u1", True))
    assert "不替它编" in other and "@biubiubiu" in other


def test_rate_limit_l3_template():
    answer = run(rb.rate_limit_fallback("c", "主人", "随便聊聊点别的", "u1", True))
    assert answer == rb.RATE_LIMIT_ANSWER


def test_other_bot_model_policy():
    answer, tag = run(rb.maybe_handle_policies(
        "c", "主人", "u1", "biubiubiu之前用的什么模型", True))
    assert tag == "other_bot_model"
    assert answer and "不替它编" in answer
