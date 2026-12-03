# -*- coding: utf-8 -*-
"""V2 构建排障四条终态路径：全部用记录的工具回执离线回放。"""
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from v2_build_flow import (  # noqa: E402
    CONDITION_NOT_MET, DELIVERY_UNKNOWN, INSUFFICIENT_EVIDENCE,
    NOT_A_FOLLOWUP, SUCCESS, classify_log, followup_build_task,
    make_recorded_providers, pick_last_failed, receipt_ok, start_build_task,
    yesterday_window,
)
from v2_task_state import TaskStore  # noqa: E402

FIXTURES = json.load(open(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "evals", "fixtures", "build_flow.json"), encoding="utf-8"))
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
FIRST_Q = "查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。"
FOLLOW_Q = "把对应的提交也带上。"


def run(coro):
    return asyncio.run(coro)


def build_store():
    return TaskStore(ttl_seconds=3600)


def providers_for(name, dm_calls):
    return make_recorded_providers(FIXTURES[name], now=NOW, dm_calls=dm_calls)


def test_yesterday_window_uses_team_timezone(monkeypatch):
    monkeypatch.setenv("TEAM_TIMEZONE", "Asia/Shanghai")
    since_ms, until_ms = yesterday_window(datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc))
    since = datetime.fromtimestamp(since_ms / 1000, tz=timezone.utc)
    until = datetime.fromtimestamp(until_ms / 1000, tz=timezone.utc)
    assert since.strftime("%Y-%m-%d %H:%M") == "2026-12-01 16:00"
    assert until.strftime("%Y-%m-%d %H:%M") == "2026-12-02 15:59"


def test_pick_last_failed_skips_success_and_other_days():
    providers = make_recorded_providers(FIXTURES["success"], now=NOW)
    since_ms, until_ms = yesterday_window(NOW)
    builds = run(providers["list_builds"](since_ms, until_ms))
    assert {b["number"] for b in builds} == {"141", "142"}
    assert pick_last_failed(builds, since_ms, until_ms)["number"] == "142"


def test_classify_log_and_strict_receipt():
    kind, snippets = classify_log(FIXTURES["success"]["logs"]["142"])
    assert kind == "dependency" and "Could not resolve" in snippets[0]
    assert classify_log(None)[0] == "unknown"
    assert classify_log("没能读取控制台日志")[0] == "unknown"
    assert classify_log("[ERROR] TypeError: bad input")[0] == "other"
    assert receipt_ok("已私聊发送成功") is True
    assert receipt_ok("私聊发送失败（对方不存在）") is False
    assert receipt_ok("[DRY-RUN] 收件人解析成功，未实际发送") is False


def test_success_path_binds_build_and_appends_commits():
    dm_calls = []
    providers = providers_for("success", dm_calls)
    store = build_store()
    first = run(start_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                 question=FIRST_Q, providers=providers,
                                 store=store, admin=True, now=NOW))
    assert first.status == SUCCESS and first.selected_object["number"] == "142"
    assert len(dm_calls) == 1 and "依赖" in dm_calls[0]["text"]
    assert dm_calls[0]["basis"]["met"] is True
    assert {e["id"] for e in first.evidence} == {"E1", "E2"}

    follow = run(followup_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                     question=FOLLOW_Q, providers=providers,
                                     store=store, admin=True, now=NOW))
    assert follow.status == SUCCESS and len(dm_calls) == 2
    assert "a1b2c3d4" in dm_calls[1]["text"]
    assert "E3" in {e["id"] for e in follow.evidence}
    joined = first.group_reply + "\n" + follow.group_reply
    assert "Could not resolve" not in joined and "npm ERR!" not in joined
    assert "已私聊" in joined


def test_condition_not_met_does_not_send_dm():
    dm_calls = []
    providers = providers_for("condition_not_met", dm_calls)
    store = build_store()
    first = run(start_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                 question=FIRST_Q, providers=providers,
                                 store=store, admin=True, now=NOW))
    assert first.status == CONDITION_NOT_MET and dm_calls == []
    assert "TypeError" not in first.group_reply
    follow = run(followup_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                     question=FOLLOW_Q, providers=providers,
                                     store=store, admin=True, now=NOW))
    assert follow.group_reply.startswith("查到") is False  # 只报状态，不重复整段排查结论
    assert dm_calls == []


def test_insufficient_evidence_records_unknown_reason():
    dm_calls = []
    providers = providers_for("insufficient_evidence", dm_calls)
    store = build_store()
    first = run(start_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                 question=FIRST_Q, providers=providers,
                                 store=store, admin=True, now=NOW))
    assert first.status == INSUFFICIENT_EVIDENCE
    assert "原因记为未知" in first.group_reply and dm_calls == []
    assert first.evidence[-1]["result"].startswith("日志不可用")


def test_delivery_timeout_locks_followup_and_never_claims_success():
    dm_calls = []
    providers = providers_for("delivery_timeout", dm_calls)
    store = build_store()
    first = run(start_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                 question=FIRST_Q, providers=providers,
                                 store=store, admin=True, now=NOW))
    assert first.status == DELIVERY_UNKNOWN
    assert "已私聊发送成功" not in first.group_reply
    assert len(dm_calls) == 1
    state = store.get("g1", "u1")
    assert state.delivery["receipt"] == "timeout" and state.delivery["locked"] is True

    follow = run(followup_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                     question=FOLLOW_Q, providers=providers,
                                     store=store, admin=True, now=NOW))
    assert follow.status == DELIVERY_UNKNOWN and len(dm_calls) == 1
    assert "已私聊补充提交" not in follow.group_reply


def test_other_user_cannot_take_over_build_task():
    dm_calls = []
    providers = providers_for("success", dm_calls)
    store = build_store()
    first = run(start_build_task(chat_id="g1", user_id="u1", sender_name="邹京龙",
                                 question=FIRST_Q, providers=providers,
                                 store=store, admin=True, now=NOW))
    assert first.status == SUCCESS
    follow = run(followup_build_task(chat_id="g1", user_id="u2", sender_name="同事",
                                     question=FOLLOW_Q, providers=providers,
                                     store=store, admin=True, now=NOW))
    assert follow.status == NOT_A_FOLLOWUP and len(dm_calls) == 1
