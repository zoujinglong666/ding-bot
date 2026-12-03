# -*- coding: utf-8 -*-
"""工具结果结构化契约：抽样必须显式，失败不可当证据。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_core.tool_result import ToolResult, safe_claim  # noqa: E402
from chat_analytics_tools import render_outsider_ranking  # noqa: E402

CHAT = ("最近消息共 200 条。以下是原始消息：\n"
        "- 时间：2026-12-02｜发言人：邹京龙｜原文：@陈潘 来了\n"
        "- 时间：2026-12-02｜发言人：赖福彬｜原文：陈潘先生怎么看\n")


def test_legacy_chat_text_produces_sample_metadata():
    result = ToolResult.from_legacy("search_chat", CHAT, evidence_id="E1")
    assert result.ok and result.total == 200 and result.sampled == 2
    assert result.truncated is True and result.evidence_id == "E1"
    assert "2 / 200 条样本" in result.scope_text(30)
    assert "不能据此说" in safe_claim(result)


def test_full_result_is_not_truncated():
    text = "关键词「x」近30天共 2 条：\n原文：甲\n原文：乙"
    result = ToolResult.from_legacy("search_chat", text)
    assert result.total == 2 and result.sampled == 2
    assert result.truncated is False
    assert safe_claim(result) is None


def test_failed_result_is_not_evidence():
    result = ToolResult.from_legacy("search_chat", "群消息检索失败（接口异常）")
    assert result.ok is False
    assert result.error and "检索失败" in result.error
    assert "没有返回可用数据" in safe_claim(result)


def test_ranking_uses_structured_scope():
    roster = ("本群「测试」，群主 叶智强，成员 1 人：\n"
              "Carter（邹京龙）（普通成员）\n机器人：智能小助手")
    result = ToolResult.from_legacy("search_chat", CHAT)
    answer = render_outsider_ranking(roster, CHAT, chat_result=result)
    assert "2 / 200 条样本" in answer
    assert "陈潘" in answer
