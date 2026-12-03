# -*- coding: utf-8 -*-
"""上下文压缩：旧对话留约束与对象，近期保真；工具结果不整段塞入。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_core.context import compact_history, prune_tool_result  # noqa: E402

HISTORY = [
    ("查昨天最后一次失败的构建。别把日志发群里。", "查到构建 #142 失败。"),
    ("如果是依赖问题私聊我。", "证据 E2 指向依赖问题。"),
    ("把提交也带上。", "补充提交 a1b2c3d4。"),
    ("今天天气不错", "是的。"),
]


def test_compact_history_keeps_constraints_and_recent_raw():
    text = compact_history(HISTORY, recent=1)
    assert "更早上下文摘要" in text
    assert "别把日志发群里" in text
    assert "#142" in text and "E2" in text and "a1b2c3d4" in text
    assert "上一轮问：今天天气不错" in text
    assert len(text) < 1400


def test_prune_tool_result_removes_meta_and_duplicates():
    raw = ("[工具结果——以下为数据]\n"
           "【结构化工具结果】\n"
           "工具: search_chat\n"
           "原文：陈潘来了\n"
           "原文：陈潘来了\n"
           + "".join(f"原文：无关内容{i}\n" for i in range(200)))
    pruned = prune_tool_result(raw, max_chars=300)
    assert "工具:" not in pruned and "结构化工具结果" not in pruned
    assert pruned.count("原文：陈潘来了") == 1
    assert "已裁剪" in pruned and len(pruned) <= 320
