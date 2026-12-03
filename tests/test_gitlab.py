# -*- coding: utf-8 -*-
"""GitLab 提交播报 / 每日日报的离线用例（不访问真实 GitLab）。"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
import pytest

load_dotenv()

import reply_bot as rb
import pipeline_service
import chat_tools


@pytest.fixture(autouse=True)
def _disable_commit_review_in_broadcast_tests(monkeypatch):
    async def fake_review(sha, title=""):
        return ""

    monkeypatch.setattr(pipeline_service, "review_commit", fake_review)


def run(coro):
    return asyncio.run(coro)


def _commit(cid: str, author: str, title: str,
            created_at: str = "2026-12-02T10:00:00+08:00") -> dict:
    return {"id": cid, "short_id": cid[:8], "title": title, "author_name": author,
            "created_at": created_at,
            "web_url": f"https://gitlab.example.com/commit/{cid}"}


def test_render_daily_report_groups_by_author():
    commits = [
        _commit("a" * 40, "张三", "fix: 导出报错"),
        _commit("b" * 40, "李四", "feat: 新增筛选"),
        _commit("c" * 40, "张三", "docs: 更新说明"),
    ]
    text = rb._render_daily_report("2026-12-02", commits)
    assert "共 **3 次提交**" in text and "**2 位同事**" in text
    assert "张三" in text and "李四" in text and "fix: 导出报错" in text
    assert "暂无提交" in rb._render_daily_report("2026-12-02", [])


def test_first_tick_records_baseline_without_praise(monkeypatch):
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    async def fake_commits(since_iso="", per_page=100, branch=None):
        if branch and branch != "test":
            return []
        return [_commit("a" * 40, "张三", "init")]

    async def no_report(state):
        return None

    monkeypatch.setattr(pipeline_service, "send_reply", fake_send)
    monkeypatch.setattr(pipeline_service, "_gitlab_commits", fake_commits)
    monkeypatch.setattr(pipeline_service, "_maybe_daily_report", no_report)
    monkeypatch.setattr(pipeline_service, "_save_gitlab_state", lambda st: None)
    state: dict = {}
    run(pipeline_service._gitlab_tick(state))
    assert sent == []  # 首次启动不能补发历史提交
    assert state["initialized"] is True
    assert state["seen"] == ["a" * 40]


def test_new_commit_praised_once(monkeypatch):
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    async def fake_commits(since_iso="", per_page=100, branch=None):
        if branch and branch != "test":
            return []
        return [_commit("a" * 40, "张三", "old"),
                _commit("b" * 40, "李四", "feat: 新功能")]

    async def no_report(state):
        return None

    monkeypatch.setattr(pipeline_service, "send_reply", fake_send)
    monkeypatch.setattr(pipeline_service, "_gitlab_commits", fake_commits)
    monkeypatch.setattr(pipeline_service, "_maybe_daily_report", no_report)
    monkeypatch.setattr(pipeline_service, "_save_gitlab_state", lambda st: None)
    state = {"initialized": True, "seen": ["a" * 40]}
    pipeline_service.pending_build_prompt.clear()
    run(pipeline_service._gitlab_tick(state))
    assert len(sent) == 2
    assert "李四" in sent[0] and "feat: 新功能" in sent[0]
    assert "构建" in sent[1] and "jenkins" in sent[1]
    assert "b" * 40 in state["seen"]
    # 同一批提交再次轮询不能重复播报、也不能重复询问构建
    run(pipeline_service._gitlab_tick(state))
    assert len(sent) == 2


def test_many_commits_combined_into_one_message(monkeypatch):
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    async def fake_commits(since_iso="", per_page=100, branch=None):
        if branch and branch != "test":
            return []
        return [_commit(f"{i}" * 40, f"同事{i}", f"feat: 需求{i}") for i in range(1, 5)]

    async def no_report(state):
        return None

    monkeypatch.setattr(pipeline_service, "send_reply", fake_send)
    monkeypatch.setattr(pipeline_service, "_gitlab_commits", fake_commits)
    monkeypatch.setattr(pipeline_service, "_maybe_daily_report", no_report)
    monkeypatch.setattr(pipeline_service, "_save_gitlab_state", lambda st: None)
    state = {"initialized": True, "seen": []}
    pipeline_service.pending_build_prompt.clear()
    run(pipeline_service._gitlab_tick(state))
    assert len(sent) == 2 and "集中提交" in sent[0]
    assert "构建" in sent[1]
    assert all(f"同事{i}" in sent[0] for i in range(1, 5))


def test_merge_commit_summary_keeps_source_and_target_branch():
    title = "Merge branch 'dev-zjl-bhck-1029' into test"
    out = pipeline_service._commit_summary({"title": title})
    assert "dev-zjl-bhck-1029 → test" in out
    assert title in out


def test_build_prompt_and_request_detection():
    text = rb._build_prompt_text(4)
    assert "4 条新提交" in text and "构建" in text and "jenkins" in text.lower()
    for word in ("构建", "自动构建", "build", "触发构建", "请帮我构建一下", "构建测试环境", "重新构建"):
        assert rb._is_build_request(word) is True
    for word in ("不构建", "构建一下页面", "这个页面怎么构建", "今天吃什么"):
        assert rb._is_build_request(word) is False
    # 引用机器人「要不要构建」的询问后回复「构建」：引用原文被前置成多行，仍须命中
    quoted = ("[引用消息] 🔧 检测到 `test` 分支有 3 条新提交，需要自动构建吗？\n"
              "回复「构建」我立即触发 Jenkins（也可以随时直接对我说「构建」）。\n\n构建")
    assert rb._is_build_request(quoted) is True


def test_trigger_build_tool_reuses_fast_path(monkeypatch):
    async def fake_trigger():
        return True, "✅ 已触发 Jenkins 构建：`test.ctmy_erp_vue`"

    monkeypatch.setattr(rb, "JENKINS_ENABLED", True)
    monkeypatch.setattr(rb, "trigger_jenkins_build", fake_trigger)
    msg = run(rb._tool_trigger_build({}, {}))
    assert "已触发 Jenkins 构建" in msg


def test_trigger_build_tool_is_admin_only(monkeypatch):
    ctx = {"sender": "张三", "sender_id": "u1"}
    monkeypatch.setattr(rb, "is_admin", lambda sid="", name="": False)
    assert "仅管理员" in rb.tool_denied("trigger_build", {}, ctx)
    monkeypatch.setattr(rb, "is_admin", lambda sid="", name="": True)
    assert rb.tool_denied("trigger_build", {}, ctx) == ""
    assert "trigger_build" not in rb._planner_catalog(True)  # 写操作不进初始计划
    assert "trigger_build" not in rb._planner_catalog(False)


def test_exclusive_conflict_detection():
    sample = ("[2026-12-02T14:37:15+08:00] 当前为排它任务，请在其它任务执行完成后，再重试！")
    assert rb._is_exclusive_conflict(sample) is True
    # 正常日志里的脚本名 exclusive_run_job.php 不能误判
    assert rb._is_exclusive_conflict(
        "+ php /deploy/exclusive_run_job.php --host test3\nFinished: SUCCESS") is False


def test_jenkins_build_ref_parse():
    url = "https://jenkins.dev.ctonetech.net/job/test.ctmy_erp_vue/2878/console"
    assert rb._jenkins_build_ref(url) == \
        "https://jenkins.dev.ctonetech.net/job/test.ctmy_erp_vue/2878/"
    assert rb._jenkins_build_ref("2878").endswith("/job/test.ctmy_erp_vue/2878/")
    assert rb._jenkins_build_ref("") == ""


def test_jenkins_log_answer_formats(monkeypatch):
    async def fake_console(url):
        return "line1\n当前为排它任务，请在其它任务执行完成后，再重试！\nFinished: FAILURE"

    async def fake_api(url):
        return {"number": 2878, "building": False, "result": "FAILURE", "duration": 1000}

    monkeypatch.setattr(pipeline_service, "_jenkins_console_tail", fake_console)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    out = run(pipeline_service._jenkins_log_answer("2878"))
    assert "#2878" in out and "排它任务" in out and "/console" in out


def test_watcher_retries_once_after_exclusive(monkeypatch):
    calls = {"trigger": 0}
    sent = []

    async def fake_api(url):
        if "executable" in url:
            return {"executable": {"number": 2878,
                                   "url": "https://j/job/test.ctmy_erp_vue/2878/"}}
        return {"building": False, "result": "FAILURE", "duration": 1000,
                "url": "https://j/job/test.ctmy_erp_vue/2878/"}

    async def fake_console(url):
        return "当前为排它任务，请在其它任务执行完成后，再重试！"

    async def fake_trigger(retry_left=1, branch=None):
        calls["trigger"] += 1
        return True, "✅ 已触发 Jenkins 构建"

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    monkeypatch.setattr(pipeline_service, "_jenkins_console_tail", fake_console)
    monkeypatch.setattr(pipeline_service, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(pipeline_service, "send_reply", fake_send)
    monkeypatch.setattr(pipeline_service, "JENKINS_RETRY_DELAY", 0)
    run(pipeline_service._watch_jenkins_build("https://j/queue/item/1/", retry_left=1))
    assert calls["trigger"] == 1
    assert any("排它任务" in s for s in sent)
    assert any("已触发" in s for s in sent)


def test_permission_checked_before_params(monkeypatch):
    async def _noop(args, ctx):
        return "ok"

    monkeypatch.setitem(rb.TOOL_REGISTRY, "memory_save",
                        dict(rb.TOOL_REGISTRY["memory_save"], run=_noop))
    out, struct = run(rb._run_tool_impl(
        "memory_save", {}, {"sender": "路人", "sender_id": "u-unknown"}))
    assert "仅管理员" in out
    assert "缺少必填参数" not in out
    assert struct is None


def test_queue_notice_only_when_multiple(monkeypatch):
    sent = []

    async def fake_send(chat_id, text):
        sent.append(text)
        return True

    monkeypatch.setattr(rb, "send_reply", fake_send)
    rb._queue_notice_at.clear()
    run(rb._notify_queued("g", "u", 1))
    assert sent == []
    run(rb._notify_queued("g", "u", 2))
    assert sent and "已排队" in sent[0]




def test_trigger_tool_blocks_branch_merge(monkeypatch):
    called = {"n": 0}

    async def fake_trigger(retry_left=1):
        called["n"] += 1
        return True, "ok"

    monkeypatch.setattr(rb, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(rb, "JENKINS_ENABLED", True)
    out = run(rb._tool_trigger_build({}, {"question": "lfb-purchase>dev构建"}))
    assert "未执行" in out and called["n"] == 0


def test_enforce_build_fact_appends_real_job():
    obs = [{"tool": "trigger_build"}]
    out = rb._enforce_build_fact("主人，构建已触发 ✅\n- 项目：lfb-purchase > dev", obs)
    assert "test.ctmy_erp_vue" in out
    out2 = rb._enforce_build_fact("已触发 test.ctmy_erp_vue", obs)
    assert out2 == "已触发 test.ctmy_erp_vue"








def test_run_plan_skips_conditional_send_dm(monkeypatch):
    called = []

    async def fake_run(name, args, ctx, timeout=None):
        called.append(name)
        return "x", {}

    monkeypatch.setattr(rb, "run_tool_structured", fake_run)
    plan = {"need_tools": True, "steps": [
        {"tool": "send_dm",
         "args": {"name": "陈潘",
                  "text": "如果预测对了就发送吃饭，没对就发送对不起"}}]}
    run(rb._run_plan(plan, "g", "邹京龙", "u1", None, "测试条件私聊"))
    assert called == []


def test_write_gateway_rejects_conditional_and_placeholder():
    bad = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "如果对了就发吃饭，没对就发对不起"}, {})
    assert bad["ok"] is False
    placeholder = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "$1.content"}, {})
    assert placeholder["ok"] is False
    ok = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "今天去本十二吃饭"}, {})
    assert ok["ok"] is True


def test_write_gateway_requires_basis_for_conditional():
    ctx = {"question": "预测对了就私聊陈潘说吃饭，没对就道歉",
           "evidence": [{"id": "E1"}, {"id": "E2"}]}
    no_basis = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "今天去本十二吃饭"}, ctx)
    assert no_basis["ok"] is False and "决策记录" in no_basis["message"]
    basis = {"condition": "预测是否正确",
             "left": {"value": "主胜", "evidence": "E1"},
             "right": {"value": "主胜", "evidence": "E2"},
             "met": True, "evidence": ["E1", "E2"]}
    ok = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "今天去本十二吃饭", "basis": basis}, ctx)
    assert ok["ok"] is True
    bad = dict(basis)
    bad["evidence"] = ["E9"]
    rejected = rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "今天去本十二吃饭", "basis": bad}, ctx)
    assert rejected["ok"] is False


def test_write_gateway_plain_dm_needs_no_basis():
    assert rb.validate_write_action(
        "send_dm", {"name": "陈潘", "text": "今天去本十二吃饭"},
        {"question": "私聊陈潘说今天去本十二吃饭"})["ok"] is True


def test_write_fingerprint_stable():
    a = rb._write_fingerprint("send_dm", {"name": "陈潘", "text": "吃饭"}, {"chat_id": "g"})
    b = rb._write_fingerprint("send_dm", {"text": "吃饭", "name": "陈潘"}, {"chat_id": "g"})
    assert a == b


def test_write_dedup_ignores_repeat(monkeypatch):
    monkeypatch.setattr(rb, "ADMIN_IDS", ["u1"])
    calls = []

    async def fake_run(args, ctx):
        calls.append(1)
        return "已私聊发送成功"

    monkeypatch.setitem(rb.TOOL_REGISTRY, "send_dm",
                        {**rb.TOOL_REGISTRY["send_dm"], "run": fake_run})
    rb._WRITE_SEEN.clear()
    ctx = {"chat_id": "g", "sender": "邹京龙", "sender_id": "u1",
           "question": "私聊陈潘说今天去本十二吃饭"}
    args = {"name": "陈潘", "text": "今天去本十二吃饭"}
    first = run(rb._run_tool_impl("send_dm", args, ctx))
    second = run(rb._run_tool_impl("send_dm", args, ctx))
    assert len(calls) == 1 and "重复" in second[0]
    rb._WRITE_SEEN.clear()


def test_activity_subject():
    assert rb._activity_subject("biubiubiu在干嘛") == "biubiubiu"
    assert rb._activity_subject("根据聊天记录 查一下biubiubiu在干嘛") == "biubiubiu"
    assert rb._activity_subject("邹京龙的老大是谁") == ""


def test_search_chat_profile_question_browses_recent(monkeypatch):
    seen = {}

    async def fake_fetch(cid, kw, days, sender=""):
        seen["kw"] = kw
        return ([
            {"messageId": "1", "text": "早", "senderName": "Soren",
             "createdAt": "2026-12-02 09:00:00"},
            {"messageId": "2", "text": "在吗", "senderName": "Felix",
             "createdAt": "2026-12-02 10:00:00"},
        ], False)

    async def fake_cid(cid):
        return cid

    monkeypatch.setattr(chat_tools, "_fetch_chat_msgs", fake_fetch)
    monkeypatch.setattr(chat_tools, "resolve_full_cid", fake_cid)
    out = run(chat_tools._tool_search_chat(
        {"keyword": "性格 画像", "days": 30},
        {"chat_id": "g", "question": "根据最近30天群聊记录给每个人做性格画像"}))
    assert seen["kw"] == ""
    assert "发言人分布" in out and "Soren 1 条" in out and "Felix 1 条" in out


def test_build_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_service, "BUILD_STATE_FILE", str(tmp_path / "build_state.json"))
    pipeline_service._save_build_state(expect_after=123.0)
    assert pipeline_service._load_build_state()["expect_after"] == 123.0
    pipeline_service._save_build_state(last_reported=7, expect_after=0)
    state = pipeline_service._load_build_state()
    assert state["last_reported"] == 7 and state["expect_after"] == 0


def test_trace_id_unique():
    assert rb.new_trace_id() != rb.new_trace_id()


def test_record_request_writes_trace_and_metrics(tmp_path, monkeypatch):
    monkeypatch.setattr(rb, "TRACE_FILE", str(tmp_path / "request_trace.jsonl"))
    monkeypatch.setattr(rb, "METRICS_FILE", str(tmp_path / "metrics.json"))
    rb.METRICS.update({"requests": 0, "by_intent": {}, "tool_calls": 0,
                       "tool_failures": 0, "write_denied": 0,
                       "rate_limited": 0, "latency_ms_sum": 0})
    rb._LATENCIES.clear()
    started = rb.time.monotonic() - 0.01
    rb.record_request("t12345678", {"conversation_id": "g", "sender": "邹京龙"},
                      "测试", started,
                      {"intent": "general", "tools": ["search_chat"],
                       "tool_failures": 0}, "")
    line = json.loads((tmp_path / "request_trace.jsonl").read_text(encoding="utf-8").strip())
    assert line["trace_id"] == "t12345678" and line["tools"] == ["search_chat"]
    snap = json.loads((tmp_path / "metrics.json").read_text(encoding="utf-8"))
    assert snap["requests"] == 1 and snap["by_intent"]["general"] == 1


def test_health_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(rb, "HEALTH_FILE", str(tmp_path / "health.json"))
    rb._write_health()
    h = json.loads((tmp_path / "health.json").read_text(encoding="utf-8"))
    assert h["pid"] == os.getpid() and h["queue_max"] == rb.QUEUE_MAX


def test_planner_catalog_is_read_only():
    cat = rb._planner_catalog(True)
    assert "search_chat" in cat
    for w in ("send_dm", "send_group_message", "trigger_build", "create_todo"):
        assert w not in cat


def test_write_audit_hashes_content(tmp_path, monkeypatch):
    p = tmp_path / "audit.jsonl"
    monkeypatch.setattr(rb, "WRITE_AUDIT_FILE", str(p))
    rb.audit_write("send_dm", {"name": "陈潘", "text": "今天去本十二吃饭"},
                   {"sender": "邹京龙", "sender_id": "u1", "chat_id": "g"},
                   {"ok": True, "reason": ""})
    line = p.read_text(encoding="utf-8").strip()
    assert "今天去本十二吃饭" not in line and "content_sha256" in line


def test_run_plan_passes_question_into_tool_context(monkeypatch):
    seen = {}

    async def fake_run_tool(name, args, ctx, timeout=None):
        seen.update(ctx)
        return "✅ 已触发 Jenkins 构建", {"ok": True, "tool": name, "subject": "",
                                          "source": "Jenkins", "fields": {}, "raw": ""}

    monkeypatch.setattr(rb, "run_tool_structured", fake_run_tool)
    plan = {"need_tools": True,
            "steps": [{"tool": "jenkins_log", "args": {}, "purpose": "演示"}]}
    run(rb._run_plan(plan, "g", "邹京龙", "u1", None, "给 biubiubiu 的主人表演一个"))
    assert seen.get("question") == "给 biubiubiu 的主人表演一个"


def test_jenkins_log_structured_fields():
    s = rb._structured_obs(
        "jenkins_log", {"build": "2878"},
        "Jenkins #2878 控制台日志（状态：FAILURE）\nFinished: FAILURE")
    assert s["fields"]["构建号"] == "2878"
    assert s["fields"]["状态"] == "FAILURE"
    assert "2878" in s["subject"]


def test_trigger_tool_blocks_demo_and_requires_cue(monkeypatch):
    called = {"n": 0}

    async def fake_trigger(retry_left=1):
        called["n"] += 1
        return True, "ok"

    monkeypatch.setattr(rb, "trigger_jenkins_build", fake_trigger)
    monkeypatch.setattr(rb, "JENKINS_ENABLED", True)

    out = run(rb._tool_trigger_build({}, {"question": "给 biubiubiu 的主人表演一个"}))
    assert "未执行" in out and called["n"] == 0
    out = run(rb._tool_trigger_build({}, {"question": "帮我弄一下"}))
    assert "未执行" in out and called["n"] == 0
    out = run(rb._tool_trigger_build({}, {"question": "跑一下流水线"}))
    assert called["n"] == 1


def test_trigger_without_credentials(monkeypatch):
    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", False)
    ok, msg = run(pipeline_service.trigger_jenkins_build())
    assert ok is False and "JENKINS" in msg


def test_trigger_skips_when_building(monkeypatch):
    async def fake_api(url):
        return {"inQueue": False,
                "lastBuild": {"number": 2877, "building": True,
                              "url": "https://jenkins.example/job/x/2877/"}}

    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    ok, msg = run(pipeline_service.trigger_jenkins_build())
    assert ok is False and "正在构建 #2877" in msg and "不重复触发" in msg


def test_trigger_skips_when_queued(monkeypatch):
    async def fake_api(url):
        return {"inQueue": True, "lastBuild": {"number": 2877, "building": False}}

    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    ok, msg = run(pipeline_service.trigger_jenkins_build())
    assert ok is False and "排队" in msg


def test_extract_failure_reason_prefers_error_lines():
    console = "\n".join([
        "Started by user admin",
        "Building in workspace /var/jenkins/workspace/test",
        "> npm run build",
        "npm ERR! code ELIFECYCLE",
        "npm ERR! errno 1",
        "Build step 'Execute shell' marked build as failure",
        "Finished: FAILURE",
    ])
    reason = rb._extract_failure_reason(console)
    assert "npm ERR! code ELIFECYCLE" in reason
    assert "Started by user" not in reason


def test_status_question_detection():
    assert rb._is_status_question("test环境现在什么状态")
    assert rb._is_status_question("测试环境现在正常吗")
    assert rb._is_status_question("构建状态怎么样")
    assert rb._is_status_question("@智能小助手 test环境现在什么状态")
    assert not rb._is_status_question("测试用例状态")
    assert not rb._is_status_question("今天吃什么")


def test_pipeline_status_when_building(monkeypatch):
    async def fake_api(url):
        return {"inQueue": False,
                "lastBuild": {"number": 2880, "building": True,
                              "url": "https://jenkins.example/job/x/2880/",
                              "timestamp": int(time.time() * 1000) - 120000}}

    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    msg = run(pipeline_service.maybe_answer_pipeline_status("test环境现在什么状态"))
    assert msg and "正在构建 #2880" in msg and "2 分钟" in msg


def test_pipeline_status_success(monkeypatch):
    async def fake_api(url):
        return {"inQueue": False,
                "lastBuild": {"number": 2879, "building": False, "result": "SUCCESS",
                              "url": "https://jenkins.example/job/x/2879/",
                              "timestamp": int(time.time() * 1000) - 3600000}}

    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    msg = run(pipeline_service.maybe_answer_pipeline_status("构建状态怎么样"))
    assert msg and "最近一次构建成功" in msg and "#2879" in msg


def test_pipeline_status_includes_builder(monkeypatch):
    async def fake_api(url):
        if "tree=inQueue" in url:
            return {"inQueue": False,
                    "lastBuild": {"number": 2879, "building": False, "result": "SUCCESS",
                                  "url": "https://jenkins.example/job/x/2879/",
                                  "timestamp": int(time.time() * 1000) - 3600000}}
        return {"actions": [{"causes": [
            {"userName": "邹京龙", "shortDescription": "Started by user 邹京龙"}]}]}

    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setattr(pipeline_service, "_jenkins_api_json", fake_api)
    msg = run(pipeline_service.maybe_answer_pipeline_status("test环境现在什么状态 是谁构建的"))
    assert msg and "构建人：邹京龙" in msg
    assert pipeline_service._is_status_question("是谁构建的")


def test_branch_commands_use_separate_pipeline():
    assert rb.requested_build_branches("feat-a>dev构建") == ("feat-a", "dev")
    assert rb.requested_build_branches("dev build") == ("", "dev")
    assert rb.requested_build_branches("构建") is None
    assert "delegate_bot" not in rb.TOOL_REGISTRY
    assert "delegate_bot" not in rb.WRITE_TOOLS


def test_branch_job_receives_exact_parameters(monkeypatch):
    from unittest.mock import AsyncMock
    monkeypatch.setattr(pipeline_service, "JENKINS_ENABLED", True)
    monkeypatch.setenv("JENKINS_MERGE_JOB", "ci/merge")
    monkeypatch.setenv("JENKINS_DEV_JOB", "dev-build")
    monkeypatch.setenv("JENKINS_SOURCE_BRANCH_PARAM", "fromBranch")
    monkeypatch.setenv("JENKINS_TARGET_BRANCH_PARAM", "intoBranch")
    queue = AsyncMock(return_value=(True, ""))
    monkeypatch.setattr(pipeline_service, "_queue_job", queue)
    assert "已提交" in run(rb._tool_trigger_build({}, {"question": "feature/a>dev构建"}))
    queue.assert_awaited_once_with(pipeline_service.JENKINS_BASE_URL + "/job/ci/job/merge",
                                   {"fromBranch": "feature/a", "intoBranch": "dev"})
    assert "dev-build" in run(rb._tool_trigger_build({}, {"question": "dev build"}))
    queue.assert_awaited_with(pipeline_service.JENKINS_BASE_URL + "/job/dev-build", None)
