# -*- coding: utf-8 -*-
"""webhook 重复投递保护：系统繁忙不重试、相同内容短时间不重发。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import message_delivery as md


def run(coro):
    return asyncio.run(coro)


class _FakeResp:
    def __init__(self, result):
        self.status = 200
        self._result = result

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self._result


def _patch_session(monkeypatch, results):
    calls = []

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            calls.append(kwargs.get("json"))
            return _FakeResp(results[min(len(calls) - 1, len(results) - 1)])

    monkeypatch.setattr(md.aiohttp, "ClientSession", lambda *a, **k: _FakeSession())
    monkeypatch.setattr(md, "ROBOT_WEBHOOK", "https://oapi.dingtalk.com/robot/send?access_token=x")
    monkeypatch.setattr(md, "ROBOT_SECRET", "")
    md._recent_sends.clear()
    return calls


def test_ambiguous_system_busy_does_not_retry(monkeypatch):
    calls = _patch_session(monkeypatch, [{"errcode": -1, "errmsg": "系统繁忙"}])
    assert run(md.send_reply("", "same-text")) is True
    assert len(calls) == 1  # 不再因「系统繁忙」重试造成重复消息


def test_split_text_keeps_table_rows_without_truncation():
    text = "\n".join(f"| row{i} | value{i} |" for i in range(600))
    chunks = md._split_text(text, 600)
    assert len(chunks) > 1
    assert all("| row" in c for c in chunks)
    assert "".join(chunks).count("| row") == 600
    assert not any("截断" in c for c in chunks)


def test_long_reply_sent_as_multiple_messages(monkeypatch):
    calls = _patch_session(monkeypatch, [{"errcode": 0}])
    long_text = "\n".join(f"第{i}行内容" for i in range(1500))
    assert run(md.send_reply("", long_text)) is True
    assert len(calls) > 1
    assert not any("截断" in str(c) for c in calls)


def test_same_text_not_sent_twice_in_short_window(monkeypatch):
    calls = _patch_session(monkeypatch, [{"errcode": 0}])
    assert run(md.send_reply("", "same-text")) is True
    assert run(md.send_reply("", "same-text")) is True
    assert len(calls) == 1


def test_same_text_in_different_requests_is_delivered(monkeypatch):
    """不同人先后问出相同问题、得到相同答案时，后一条不能被去重吞掉。"""
    calls = _patch_session(monkeypatch, [{"errcode": 0}])
    token = md.bind_send_scope("request-1")
    assert run(md.send_reply("g1", "same-text")) is True
    md.reset_send_scope(token)
    token = md.bind_send_scope("request-2")
    assert run(md.send_reply("g1", "same-text")) is True
    md.reset_send_scope(token)
    assert len(calls) == 2
