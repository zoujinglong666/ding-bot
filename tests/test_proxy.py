# -*- coding: utf-8 -*-
"""代聊模式开关（管理员特殊命令）离线用例。"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb


def run(coro):
    return asyncio.run(coro)


def test_proxy_command_variants():
    for text in ("开启代聊", "打开代聊模式", "代聊开启", "请关闭代聊",
                 "关闭代聊模式", "代聊状态", "代聊模式开了吗", "关掉代聊！"):
        assert rb.PROXY_CMD_RE.match(rb._ask_text(text)), text
    for text in ("代聊", "不要代聊了", "开启代聊模式并总结今天工作"):
        assert not rb.PROXY_CMD_RE.match(rb._ask_text(text)), text
    # 引用消息前缀不能破坏命令识别
    quoted = "[引用消息] 大家先聊\n关闭代聊"
    assert rb.PROXY_CMD_RE.match(rb._ask_text(quoted))


def test_set_proxy_mode_persists(tmp_path, monkeypatch):
    state = tmp_path / "runtime_state.json"
    monkeypatch.setattr(rb, "RUNTIME_STATE_FILE", str(state))
    rb.set_proxy_mode(True)
    assert rb.PROXY_CHAT is True
    assert json.loads(state.read_text(encoding="utf-8"))["proxy_chat"] is True
    rb.set_proxy_mode(False)
    assert rb.PROXY_CHAT is False
    assert json.loads(state.read_text(encoding="utf-8"))["proxy_chat"] is False


def test_proxy_toggle_admin_only(monkeypatch):
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "send_reply", fake_send)
    monkeypatch.setattr(rb, "_write_runtime_state", lambda **kw: None)
    monkeypatch.setattr(rb, "PROXY_CHAT", False)

    assert run(rb.maybe_handle_proxy_command("g", "邹京龙", "u1", "开启代聊", True))
    assert rb.PROXY_CHAT is True and "已开启" in sent[-1]

    assert run(rb.maybe_handle_proxy_command("g", "邹京龙", "u1", "代聊状态", True))
    assert "当前：开启" in sent[-1]

    # 非管理员不能关闭
    assert run(rb.maybe_handle_proxy_command("g", "路人", "u2", "关闭代聊", False))
    assert rb.PROXY_CHAT is True and "仅管理员" in sent[-1]

    assert run(rb.maybe_handle_proxy_command("g", "邹京龙", "u1", "关闭代聊", True))
    assert rb.PROXY_CHAT is False and "已关闭" in sent[-1]
