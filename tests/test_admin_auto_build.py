# -*- coding: utf-8 -*-
"""管理员提交自动构建 + test/dev 分支 Jenkins 任务映射的离线用例。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import agent_intent as ai
import pipeline_service as ps
import reply_bot as rb


def run(coro):
    return asyncio.run(coro)


def test_branch_job_mapping():
    assert ps._job_for_branch("dev") == ps.JENKINS_DEV_JOB
    assert ps._job_url_for_branch("dev") == ps.JENKINS_DEV_JOB_URL
    assert ps._job_for_branch("test") == ps.JENKINS_JOB
    assert ps._job_url_for_branch("test") == ps.JENKINS_JOB_URL
    assert "test.ctmy_erp_vue" not in ps._job_url_for_branch("dev")


def test_admin_commit_detection(monkeypatch):
    monkeypatch.setattr(ps, "ADMIN_COMMIT_AUTHORS", ("admin",))
    monkeypatch.setattr(ps, "ADMIN_COMMIT_EMAILS", ("boss@example.com",))
    assert ps._is_admin_commit({"author_name": "Admin"})
    assert ps._is_admin_commit({"author_email": "BOSS@example.com"})
    assert not ps._is_admin_commit({"author_name": "普通同事"})
    assert not ps._is_admin_commit({})


def test_auto_build_on_admin_dev_commit(monkeypatch):
    called = {}
    sent = []

    async def fake_trigger(retry_left=ps.JENKINS_RETRY_TIMES, branch=None):
        called["branch"] = branch
        return True, "已排队"

    async def fake_send(chat_id, msg):
        sent.append(msg)
        return True

    monkeypatch.setattr(ps, "JENKINS_ENABLED", True)
    monkeypatch.setattr(ps, "ADMIN_COMMIT_AUTHORS", ("admin",))
    monkeypatch.setattr(ps, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(ps, "send_reply", fake_send)

    handled = run(ps._maybe_auto_build_admin([{"author_name": "Admin"}], "dev"))
    assert handled is True
    assert called["branch"] == "dev"
    assert any("自动触发" in msg and "dev" in msg for msg in sent)


def test_non_admin_commit_still_asks_for_build(monkeypatch):
    asked = []

    async def fake_ask(n, branch=None):
        asked.append((n, branch))

    monkeypatch.setattr(ps, "JENKINS_ENABLED", True)
    monkeypatch.setattr(ps, "ADMIN_COMMIT_AUTHORS", ("admin",))
    monkeypatch.setattr(ps, "_ask_build", fake_ask)

    state = {}
    ps._branch_state(state, "dev")["initialized"] = True

    async def fake_commits(since_iso="", per_page=100, branch=None):
        return [{"id": "c" * 40, "author_name": "普通同事", "title": "feat: x",
                 "created_at": "2026-12-03T10:00:00+08:00"}]

    async def fake_announce(commits, branch=None):
        return None

    async def no_report(state):
        return None

    async def fake_save(state):
        return None

    monkeypatch.setattr(ps, "GITLAB_WATCH_BRANCHES", ["dev"])
    monkeypatch.setattr(ps, "_gitlab_commits", fake_commits)
    monkeypatch.setattr(ps, "_announce_new_commits", fake_announce)
    monkeypatch.setattr(ps, "_maybe_daily_report", no_report)
    monkeypatch.setattr(ps, "_save_gitlab_state", fake_save)

    run(ps._gitlab_tick(state))
    assert asked == [(1, "dev")]


def test_normalize_build_slots():
    out = ai._normalize_intent_result({
        "intent": "build",
        "slots": {"action": "trigger", "branch": "dev", "source": "feat-a", "target": "dev"},
    }, {"intent": "general", "slots": {}}, "feat-a>dev 构建")
    assert out["intent"] == "build"
    assert out["slots"]["branch"] == "dev"
    assert out["slots"]["source"] == "feat-a"
    assert out["slots"]["target"] == "dev"


def test_build_intent_triggers_branch_from_model(monkeypatch):
    called = {}
    sent = []

    async def fake_trigger(branch=None):
        called["branch"] = branch
        return True, "已触发"

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(rb, "send_reply", fake_send)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    intent = {"intent": "build", "slots": {"action": "trigger", "branch": "dev"}}
    handled = run(rb.maybe_answer_build_intent(
        "g1", "邹京龙", "u1", "构建 dev", intent, True))
    assert handled is True
    assert called["branch"] == "dev"
    assert any("已触发" in msg for msg in sent)


def test_build_intent_requires_admin(monkeypatch):
    called = []
    sent = []

    async def fake_trigger(branch=None):
        called.append(branch)
        return True, "已触发"

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(rb, "send_reply", fake_send)
    monkeypatch.setattr(rb, "record_history", lambda *a, **k: None)

    intent = {"intent": "build", "slots": {"action": "trigger", "branch": "dev"}}
    handled = run(rb.maybe_answer_build_intent(
        "g1", "路人", "u2", "构建 dev", intent, False))
    assert handled is True
    assert called == []
    assert any("管理员" in msg for msg in sent)
