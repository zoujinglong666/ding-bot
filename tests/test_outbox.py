# -*- coding: utf-8 -*-
"""写操作 outbox：幂等占位、状态机与对账。"""
import asyncio
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reply_bot as rb  # noqa: E402
from agent_core.outbox import Outbox, make_key  # noqa: E402
from v2_build_flow import make_recorded_providers  # noqa: E402
from v2_task_state import TaskStore  # noqa: E402

FIXTURE = json.load(open(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "evals", "fixtures", "build_flow.json"), encoding="utf-8"))["success"]
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
QUESTION = "查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。"


def test_claim_is_idempotent_and_reconcile_updates_state(tmp_path):
    box = Outbox(str(tmp_path / "outbox.sqlite"))
    key = make_key("g1", "send_dm", "陈潘", "dependency", "hello")
    assert box.claim(key, "send_dm", "g1", "陈潘", "dependency", "abc") is True
    assert box.claim(key, "send_dm", "g1", "陈潘", "dependency", "abc") is False
    assert box.get(key)["state"] == "pending"

    box.mark(key, "sent")
    assert [r["idempotency_key"] for r in box.awaiting_reconcile()] == [key]
    stats = box.reconcile(lambda row: "confirmed")
    assert stats["confirmed"] == 1
    assert box.get(key)["state"] == "confirmed"

    key2 = make_key("g1", "send_dm", "陈潘", "commits", "hello2")
    box.claim(key2, "send_dm", "g1", "陈潘", "commits", "def")
    box.mark(key2, "unknown", "timeout")
    assert box.reconcile(lambda row: "unknown")["unknown"] >= 1
    assert box.get(key2)["state"] == "unknown"


def test_v2_build_deduplicates_via_outbox(tmp_path, monkeypatch):
    box = Outbox(str(tmp_path / "outbox.sqlite"))
    calls = []

    async def fake_send_dm(args, ctx):
        calls.append(args)
        return "已私聊发送成功"

    monkeypatch.setattr(rb, "OUTBOX", box)
    monkeypatch.setattr(rb, "V2_OUTBOX_ENABLED", True)
    monkeypatch.setattr(rb, "_tool_send_dm", fake_send_dm)
    monkeypatch.setattr(rb, "v2_task_store", TaskStore(ttl_seconds=3600))
    monkeypatch.setattr(rb, "default_read_providers",
                        lambda: make_recorded_providers(FIXTURE, now=NOW))

    first = asyncio.run(rb.maybe_handle_v2_build_task(
        "g1", "邹京龙", "u1", QUESTION, True))
    assert "已私聊发送成功" in first
    assert len(calls) == 1

    second = asyncio.run(rb.maybe_handle_v2_build_task(
        "g1", "邹京龙", "u1", QUESTION, True))
    assert "重复投递已拦截" in second or "未确认送达" in second
    assert len(calls) == 1
    assert len(box.awaiting_reconcile()) == 1
