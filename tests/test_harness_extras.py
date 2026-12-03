# -*- coding: utf-8 -*-
"""文章启发：运行时约束注入与 Skills 渐进披露。"""
import os
import sys
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.constraints import ConstraintStore  # noqa: E402
from agent_core.skills import SKILLS  # noqa: E402


def test_constraint_store_extracts_and_deduplicates():
    store = ConstraintStore(ttl_seconds=60)
    items = store.add("g1", "u1", "查构建。别把日志发群里。只发我私聊。")
    assert len(items) == 2
    again = store.add("g1", "u1", "别忘了刚才说的，别把日志发群里。")
    assert len(again) == 2
    text = store.text("g1", "u1")
    assert "别把日志发群里" in text and "只发我私聊" in text
    store.clear("g1", "u1")
    assert store.text("g1", "u1") == ""


def test_policy_router_registers_skills():
    router = rb.get_policy_router()
    assert len(router.policies) == 5
    skills = SKILLS.describe()
    names = {s["name"] for s in skills}
    assert {"roleplay_compare", "batch_avatar", "build_troubleshoot",
            "chat_ranking", "other_bot_model"} <= names
    assert "趣味角色扮演" in SKILLS.brief()


def test_recent_context_uses_compaction():
    rb.histories.clear()
    rb.histories[("g1", "u1")] = deque([
        ("查昨天失败构建，别把日志发群里", "查到构建 #142 失败"),
        ("如果是依赖问题私聊我", "证据 E2 指向依赖问题"),
        ("把提交也带上", "补充提交 a1b2c3d4"),
        ("今天天气不错", "是的"),
    ], maxlen=10)
    text = rb._recent_context("g1", "u1")
    assert "更早上下文摘要" in text
    assert "别把日志发群里" in text
    assert "上一轮问：今天天气不错" in text
    rb.histories.clear()
