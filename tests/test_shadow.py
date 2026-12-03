# -*- coding: utf-8 -*-
"""Shadow 日志解析回归（不发真实请求）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals"))

import shadow  # noqa: E402


def test_extract_questions_dedup_and_filter(tmp_path):
    p = tmp_path / "bot.log"
    p.write_text(
        "[MSG] 甲@x: 构建\n"
        "[MSG] 甲@x: 构建\n"
        "[MSG] 乙@x: 你好\n"
        "[MSG] 丙@x: 开启代聊\n"
        "[MSG] 丁@x: [图片消息](mediaId=1)\n"
        "noise line\n",
        encoding="utf-8")
    assert shadow.extract_questions(str(p), limit=10) == ["构建", "你好"]


def test_extract_questions_tail_limit(tmp_path):
    p = tmp_path / "bot.log"
    p.write_text("[MSG] 甲@x: 第一\n[MSG] 甲@x: 第二\n[MSG] 甲@x: 第三\n",
                 encoding="utf-8")
    assert shadow.extract_questions(str(p), limit=2) == ["第二", "第三"]
