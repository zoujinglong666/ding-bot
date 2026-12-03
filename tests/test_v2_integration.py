# -*- coding: utf-8 -*-
"""真实消息入口 -> V2 闭环的接线测试（不发钉钉、不联网、不调模型）。"""
import asyncio
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.outbox import Outbox  # noqa: E402
from v2_build_flow import make_recorded_providers  # noqa: E402
from v2_task_state import TaskStore  # noqa: E402

FIXTURE = json.load(open(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "evals", "fixtures", "build_flow.json"), encoding="utf-8"))["success"]


def run(coro):
    return asyncio.run(coro)


def test_entry_point_runs_two_turn_scenario(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(rb, "OUTBOX", Outbox(str(tmp_path / "outbox.sqlite")))
    monkeypatch.setattr(rb, "default_read_providers",
                        lambda: make_recorded_providers(FIXTURE, now=now))

    async def fake_send_dm(args, ctx):
        return "已私聊发送成功"

    monkeypatch.setattr(rb, "_tool_send_dm", fake_send_dm)
    monkeypatch.setattr(rb, "v2_task_store", TaskStore(ttl_seconds=3600))
    monkeypatch.setattr(rb, "V2_TASK_FLOW_ENABLED", True)

    first = run(rb.maybe_handle_v2_build_task(
        "g1", "邹京龙", "u1",
        "查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。", True))
    assert first and "已私聊发送成功" in first and "Could not resolve" not in first

    follow = run(rb.maybe_handle_v2_build_task(
        "g1", "邹京龙", "u1", "把对应的提交也带上。", True))
    assert follow and "已私聊补充提交" in follow and "a1b2c3d4" not in follow

    unrelated = run(rb.maybe_handle_v2_build_task(
        "g1", "邹京龙", "u1", "今天天气不错", True))
    assert unrelated is None
