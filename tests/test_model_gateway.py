# -*- coding: utf-8 -*-
"""双模型网关：429 故障转移、reasoning 透传与降级边界。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import model_gateway as gw


class _Resp:
    def __init__(self, text):
        class _Msg:
            content = text

        class _Choice:
            message = _Msg()

        self.choices = [_Choice()]


class _Completions:
    def __init__(self, owner):
        self.owner = owner

    async def create(self, **kwargs):
        self.owner.calls.append(kwargs)
        if self.owner.error:
            raise self.owner.error
        return _Resp("ok")


class _Chat:
    def __init__(self, owner):
        self.completions = _Completions(owner)


class _FakeClient:
    def __init__(self, error=None):
        self.calls = []
        self.error = error
        self.chat = _Chat(self)


def _ask(client, messages=None):
    return asyncio.run(client.chat.completions.create(
        model="agnes-3.0-flash",
        messages=messages or [{"role": "user", "content": "hi"}]))


def test_rate_limit_fails_over_to_backup(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "1")
    monkeypatch.setenv("MODEL_COOLDOWN_SECONDS", "60")
    gw.reset_cooldown()
    primary = _FakeClient(error=RuntimeError("HTTP 429 rate limit exceeded"))
    backup = _FakeClient()
    client = gw.DualModelClient(primary=primary, backup=backup)

    result = _ask(client)

    assert result.choices[0].message.content == "ok"
    assert len(primary.calls) == 1
    assert len(backup.calls) == 1
    assert backup.calls[0]["model"] == gw.backup_model()
    gw.reset_cooldown()


def test_non_rate_limit_error_is_not_swallowed(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "1")
    gw.reset_cooldown()
    primary = _FakeClient(error=OSError("network down"))
    backup = _FakeClient()
    client = gw.DualModelClient(primary=primary, backup=backup)

    try:
        _ask(client)
        assert False, "非限流错误应原样抛出"
    except OSError:
        pass
    assert len(backup.calls) == 0
    gw.reset_cooldown()


def test_backup_missing_raises_after_rate_limit(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "1")
    gw.reset_cooldown()
    primary = _FakeClient(error=RuntimeError("HTTP 429 too many requests"))
    client = gw.DualModelClient(primary=primary, backup=None)

    try:
        _ask(client)
        assert False, "备用未配置时应抛出原限流错误"
    except RuntimeError as exc:
        assert "429" in str(exc)
    gw.reset_cooldown()


def test_failover_can_be_disabled(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "0")
    gw.reset_cooldown()
    primary = _FakeClient(error=RuntimeError("HTTP 429"))
    backup = _FakeClient()
    client = gw.DualModelClient(primary=primary, backup=backup)

    try:
        _ask(client)
        assert False, "关闭故障转移后应保留原有 429 行为"
    except RuntimeError:
        pass
    assert len(backup.calls) == 0
    gw.reset_cooldown()


def test_cooldown_skips_primary(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "1")
    monkeypatch.setenv("MODEL_COOLDOWN_SECONDS", "60")
    gw.reset_cooldown()
    primary = _FakeClient(error=RuntimeError("HTTP 429"))
    backup = _FakeClient()
    client = gw.DualModelClient(primary=primary, backup=backup)

    _ask(client)
    _ask(client, [{"role": "user", "content": "second"}])

    assert len(primary.calls) == 1  # 冷却期内不再打主模型
    assert len(backup.calls) == 2
    assert client.using_backup is True
    gw.reset_cooldown()


def test_reasoning_details_pass_through_unchanged(monkeypatch):
    monkeypatch.setenv("FAILOVER_ENABLED", "1")
    monkeypatch.setenv("OPENROUTER_REASONING", "1")
    gw.reset_cooldown()
    primary = _FakeClient(error=RuntimeError("HTTP 429"))
    backup = _FakeClient()
    client = gw.DualModelClient(primary=primary, backup=backup)
    messages = [
        {"role": "user", "content": "How many r's in strawberry?"},
        {"role": "assistant", "content": "3",
         "reasoning_details": [{"type": "thinking", "text": "s-t-r-a..."}]},
        {"role": "user", "content": "Are you sure?"},
    ]

    _ask(client, messages)

    assert backup.calls[0]["messages"] == messages
    assert backup.calls[0]["extra_body"]["reasoning"] == {"enabled": True}
    assert "reasoning" not in primary.calls[0]  # 主模型不吃 OpenRouter 专有参数
    gw.reset_cooldown()


def test_assistant_message_keeps_reasoning_details():
    class _Msg:
        content = "3"
        model_extra = {"reasoning_details": [{"type": "thinking", "text": "s-t-r-a..."}]}

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    assert gw.assistant_message(_Resp()) == {
        "role": "assistant",
        "content": "3",
        "reasoning_details": [{"type": "thinking", "text": "s-t-r-a..."}],
    }


def test_backup_only_setup(monkeypatch):
    monkeypatch.setenv("OPENROUTER_REASONING", "0")
    backup = _FakeClient()
    client = gw.DualModelClient(primary=None, backup=backup)

    result = _ask(client)

    assert result.choices[0].message.content == "ok"
    assert len(backup.calls) == 1
    assert client.using_backup is True
    assert "extra_body" not in backup.calls[0]
