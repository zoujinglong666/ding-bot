# -*- coding: utf-8 -*-
"""扩展回归测试：覆盖 GitLab MR、事件流补偿、历史隔离与接入网关。"""
import asyncio
import contextlib
import io
import unittest
from collections import deque
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.tools import chat_tools
from app.integrations import gitlab_merge_cli
from app.tools import gitlab_tools
from app.runtime import reply_bot
from app.agent_core import code_sandbox
from app.agent_core.content_semantics import analyze_content
from app.agent_core.gateway.inbound import InboundGateway

MR_URL = "https://gitlab.example.com/owner/repository/-/merge_requests/1"


class _StopLoop(Exception):
    pass


class MergeRequestCommandTest(unittest.TestCase):
    def test_more_command_variants(self):
        expected = "gitlab:mr:develop:uat"
        cases = (
            "帮我把 develop 合并至 uat",
            "把 develop 合并进 uat",
            "创建 mr develop -> uat",
            "merge request develop into uat",
            "develop 到 uat",
            "合并 develop 到 uat。",
            "@智能小助手 合并 develop 到 uat",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(analyze_content(text).command, expected)

    def test_invalid_or_ambiguous_commands_ignored(self):
        cases = (
            "合并请求 1 的状态是什么",
            "develop 是哪个分支",
            "把代码合并到 uat",
            "合并 develop 到 uat 吗",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(analyze_content(text).command, "")


class CreateMergeRequestTest(unittest.TestCase):
    def test_reject_invalid_branch(self):
        result = asyncio.run(gitlab_tools.create_merge_request("bad branch!", "uat"))
        self.assertFalse(result["ok"])

    def test_reject_same_branch(self):
        result = asyncio.run(gitlab_tools.create_merge_request("uat", "uat"))
        self.assertFalse(result["ok"])
        self.assertIn("相同", result["error"])

    def test_reuse_open_merge_request_without_post(self):
        existing = {"iid": 1, "web_url": MR_URL, "title": "旧 MR",
                    "source_branch": "develop", "target_branch": "uat"}
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(return_value=(existing, ""))), \
                patch.object(gitlab_tools, "_api_request", AsyncMock()) as api:
            result = asyncio.run(gitlab_tools.create_merge_request("develop", "uat"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["web_url"], MR_URL)
        api.assert_not_called()

    def test_create_success_uses_latest_commit_title(self):
        created = {"iid": 1, "web_url": MR_URL, "title": "fix(wms): 修 bug",
                   "source_branch": "develop", "target_branch": "uat"}
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(return_value=(None, ""))), \
                patch.object(gitlab_tools, "_latest_commit",
                             AsyncMock(return_value={"subject": "fix(wms): 修 bug", "sha": "abc1234567"})), \
                patch.object(gitlab_tools, "_api_request",
                             AsyncMock(return_value=(created, ""))) as api:
            result = asyncio.run(gitlab_tools.create_merge_request("develop", "uat"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["created"])
        self.assertEqual(result["web_url"], MR_URL)
        payload = api.call_args.kwargs["payload"]
        self.assertEqual(payload["title"], "fix(wms): 修 bug")
        self.assertEqual(payload["source_branch"], "develop")
        self.assertFalse(payload["squash"])
        self.assertFalse(payload["remove_source_branch"])

    def test_custom_title_overrides_commit_title(self):
        created = {"iid": 1, "web_url": MR_URL, "title": "自定义标题",
                   "source_branch": "develop", "target_branch": "uat"}
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(return_value=(None, ""))), \
                patch.object(gitlab_tools, "_latest_commit",
                             AsyncMock(return_value={"subject": "fix bug", "sha": "abc"})), \
                patch.object(gitlab_tools, "_api_request",
                             AsyncMock(return_value=(created, ""))) as api:
            asyncio.run(gitlab_tools.create_merge_request(
                "develop", "uat", title="自定义标题"))
        self.assertEqual(api.call_args.kwargs["payload"]["title"], "自定义标题")

    def test_no_diff_is_reported_as_success_without_link(self):
        err = "无法创建合并请求：GitLab 返回 HTTP 400（Source branch develop is already up to date）"
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(return_value=(None, ""))), \
                patch.object(gitlab_tools, "_latest_commit", AsyncMock(return_value={})), \
                patch.object(gitlab_tools, "_api_request", AsyncMock(return_value=(None, err))):
            result = asyncio.run(gitlab_tools.create_merge_request("develop", "uat"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["no_changes"])
        self.assertNotIn("web_url", result)

    def test_403_hints_token_scope(self):
        err = "无法创建合并请求：GitLab 返回 HTTP 403（insufficient_scope）"
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(return_value=(None, ""))), \
                patch.object(gitlab_tools, "_latest_commit", AsyncMock(return_value={})), \
                patch.object(gitlab_tools, "_api_request", AsyncMock(return_value=(None, err))):
            result = asyncio.run(gitlab_tools.create_merge_request("develop", "uat"))
        self.assertFalse(result["ok"])
        self.assertIn("api 权限", result["error"])

    def test_already_exists_error_rechecks_and_reuses(self):
        existing = {"iid": 1, "web_url": MR_URL, "title": "旧 MR",
                    "source_branch": "develop", "target_branch": "uat"}
        err = "无法创建合并请求：GitLab 返回 HTTP 400（Merge request already exists）"
        responses = [(None, err), (existing, "")]
        with patch.object(gitlab_tools, "_find_open_merge_request",
                          AsyncMock(side_effect=[(None, ""), (existing, "")])), \
                patch.object(gitlab_tools, "_latest_commit", AsyncMock(return_value={})), \
                patch.object(gitlab_tools, "_api_request",
                             AsyncMock(side_effect=responses)):
            result = asyncio.run(gitlab_tools.create_merge_request("develop", "uat"))
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["web_url"], MR_URL)

    def test_branch_cleaner_rejects_traversal(self):
        for branch in ("", "../evil", "feature//x", "feature/", "bad branch"):
            with self.subTest(branch=branch):
                self.assertIsNone(gitlab_tools._clean_branch(branch))


class MergeCommandHandlerTest(unittest.TestCase):
    def setUp(self):
        self.semantics = SimpleNamespace(command="gitlab:mr:develop:uat")

    def test_non_admin_is_rejected_without_api_call(self):
        with patch.object(reply_bot, "send_reply", AsyncMock()) as send, \
                patch.object(reply_bot, "create_merge_request", AsyncMock()) as create:
            handled = asyncio.run(reply_bot.maybe_handle_merge_command(
                "cid", "张三", "oid", "合并 develop 到 uat", False, self.semantics))
        self.assertTrue(handled)
        create.assert_not_called()
        self.assertIn("仅管理员", send.call_args.args[1])

    def test_admin_gets_created_link(self):
        result = {"ok": True, "created": True, "web_url": MR_URL,
                  "message": "合并请求 !1 已创建"}
        with patch.object(reply_bot, "send_reply", AsyncMock()) as send, \
                patch.object(reply_bot, "create_merge_request",
                             AsyncMock(return_value=result)) as create:
            handled = asyncio.run(reply_bot.maybe_handle_merge_command(
                "cid", "主人", "admin-oid", "合并 develop 到 uat", True, self.semantics))
        self.assertTrue(handled)
        self.assertEqual(create.call_args.args, ("develop", "uat"))
        self.assertIn(MR_URL, send.call_args.args[1])
        self.assertIn("develop → uat", send.call_args.args[1])

    def test_admin_gets_no_diff_message(self):
        result = {"ok": True, "no_changes": True, "message": "当前没有待合并差异"}
        with patch.object(reply_bot, "send_reply", AsyncMock()) as send, \
                patch.object(reply_bot, "create_merge_request", AsyncMock(return_value=result)):
            asyncio.run(reply_bot.maybe_handle_merge_command(
                "cid", "主人", "admin-oid", "合并 develop 到 uat", True, self.semantics))
        self.assertEqual(send.call_args.args[1], "当前没有待合并差异")

    def test_admin_gets_error_message(self):
        result = {"ok": False, "error": "GITLAB_TOKEN 缺少 api 权限"}
        with patch.object(reply_bot, "send_reply", AsyncMock()) as send, \
                patch.object(reply_bot, "create_merge_request", AsyncMock(return_value=result)):
            asyncio.run(reply_bot.maybe_handle_merge_command(
                "cid", "主人", "admin-oid", "合并 develop 到 uat", True, self.semantics))
        self.assertIn("创建失败", send.call_args.args[1])

    def test_non_merge_command_is_not_handled(self):
        semantics = SimpleNamespace(command="")
        with patch.object(reply_bot, "send_reply", AsyncMock()) as send, \
                patch.object(reply_bot, "create_merge_request", AsyncMock()) as create:
            handled = asyncio.run(reply_bot.maybe_handle_merge_command(
                "cid", "张三", "oid", "你好", False, semantics))
        self.assertFalse(handled)
        send.assert_not_called()
        create.assert_not_called()


class MissedMessageCatchupTest(unittest.TestCase):
    def setUp(self):
        reply_bot._processed_message_ids.clear()

    def _run_one_poll(self, messages):
        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 2:
                raise _StopLoop()
            return None

        queue = object()
        with patch.object(reply_bot.asyncio, "sleep", new=fake_sleep), \
                patch.object(reply_bot, "_CATCHUP_START_TS", 0), \
                patch.object(reply_bot, "GROUP_IDS", ["cid-test=="]), \
                patch.object(reply_bot, "is_group_allowed", MagicMock(return_value=True)), \
                patch.object(reply_bot, "run_dws_json",
                             AsyncMock(return_value={"messages": messages})), \
                patch.object(reply_bot, "fast_path_ok",
                             MagicMock(return_value=(True, "查询最近做了什么"))), \
                patch.object(reply_bot, "mark_content_seen", MagicMock(return_value=True)), \
                patch.object(reply_bot, "enqueue_event", MagicMock()) as enqueue, self.assertRaises(_StopLoop):
            asyncio.run(reply_bot.missed_message_catchup_loop(queue))
        return enqueue

    def test_catches_missed_mention(self):
        messages = [{"messageId": "msg-1", "sender": "张三",
                     "senderId": "oid-1", "text": "@智能小助手2 李四最近做了什么"}]
        enqueue = self._run_one_poll(messages)
        enqueue.assert_called_once()
        evt, question = enqueue.call_args.args[1]
        self.assertEqual(evt["message_id"], "msg-1")
        self.assertEqual(question, "查询最近做了什么")

    def test_skips_already_processed_message_id(self):
        reply_bot.mark_message_seen("msg-1")
        messages = [{"messageId": "msg-1", "sender": "张三",
                     "senderId": "oid-1", "text": "@智能小助手2 李四最近做了什么"}]
        enqueue = self._run_one_poll(messages)
        enqueue.assert_not_called()

    def test_ignores_message_without_mention(self):
        messages = [{"messageId": "msg-2", "sender": "张三",
                     "senderId": "oid-1", "text": "bug"}]
        enqueue = self._run_one_poll(messages)
        enqueue.assert_not_called()

    def test_handles_dws_error_without_enqueue(self):
        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 2:
                raise _StopLoop()
            return None

        with patch.object(reply_bot.asyncio, "sleep", new=fake_sleep), \
                patch.object(reply_bot, "GROUP_IDS", ["cid-test=="]), \
                patch.object(reply_bot, "is_group_allowed", MagicMock(return_value=True)), \
                patch.object(reply_bot, "run_dws_json",
                             AsyncMock(return_value={"error": "dws down"})), \
                patch.object(reply_bot, "enqueue_event", MagicMock()) as enqueue, self.assertRaises(_StopLoop):
            asyncio.run(reply_bot.missed_message_catchup_loop(object()))
        enqueue.assert_not_called()


class GreetingConsistencyTest(unittest.TestCase):
    def test_night_context_rewrites_morning_greeting(self):
        question = "夜幕轻垂，星光温柔。愿你在这静谧的夜中安好。好梦，早安，晚安。"
        answer = "早安呀～新的一天，记得元气满满，愿今天的代码顺利 ☀️"
        fixed = reply_bot._enforce_greeting_consistency(answer, question)
        self.assertNotIn("早安", fixed)
        self.assertNotIn("新的一天", fixed)
        self.assertNotIn("元气满满", fixed)
        self.assertIn("晚上好呀", fixed)
        self.assertIn("🌙", fixed)

    def test_night_context_wins_when_both_cues_present(self):
        question = "夜幕降临，好梦，早安，晚安。"
        answer = "早安！新的一天加油 ☀️"
        fixed = reply_bot._enforce_greeting_consistency(answer, question)
        self.assertEqual(fixed, "晚上好！今晚加油 🌙")

    def test_morning_context_rewrites_night_greeting(self):
        question = "早安，清晨的阳光真好。"
        answer = "晚安呀，今晚好好休息 🌙"
        fixed = reply_bot._enforce_greeting_consistency(answer, question)
        self.assertIn("早上好呀", fixed)
        self.assertIn("☀️", fixed)
        self.assertNotIn("晚安", fixed)

    def test_neutral_question_keeps_answer(self):
        answer = "早安呀，今天也要开心"
        self.assertEqual(reply_bot._enforce_greeting_consistency(answer, "在吗"), answer)


class BuildMessagesTest(unittest.TestCase):
    def test_history_is_user_data_not_assistant_answer(self):
        key = ("prompt-test", "测试用户")
        hist = reply_bot.histories.setdefault(key, deque(maxlen=10))
        hist.clear()
        hist.append(("旧问题", "旧答案：自定义是机器人"))
        try:
            messages = reply_bot.build_messages(key[0], key[1], "新问题")
        finally:
            hist.clear()
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertNotIn("（历史回答，仅供参考，非事实来源）", messages[-1]["content"])
        self.assertIn("历史对话只用于理解本轮指代和语气", messages[0]["content"])

    def test_current_question_always_last(self):
        messages = reply_bot.build_messages("prompt-empty", "测试用户", "今天天气怎么样")
        self.assertTrue(messages[-1]["content"].endswith("测试用户 问：今天天气怎么样"))


class InboundGatewayTest(unittest.TestCase):
    def _gateway(self, proxy=False, skip=()):
        return InboundGateway(
            ["cid-1"], "智能小助手",
            lambda a, b: a == b,
            lambda event_id: event_id not in self.seen,
            lambda q, evt: f"【引用】\n{q}" if evt.get("quote") else q,
            lambda content: content.split("@智能小助手", 1)[1].strip()
            if "@智能小助手" in content else None,
            lambda text: text,
            lambda evt: False,
            skip_senders=list(skip), proxy_chat=proxy)

    def setUp(self):
        self.seen = set()

    def test_mention_triggers(self):
        ok, question = self._gateway().fast_path_ok(
            {"event_id": "1", "sender": "张三", "content": "@智能小助手 你好"})
        self.assertTrue(ok)
        self.assertEqual(question, "你好")

    def test_non_mention_does_not_trigger_without_proxy(self):
        ok, _ = self._gateway().fast_path_ok(
            {"event_id": "2", "sender": "张三", "content": "大家好"})
        self.assertFalse(ok)

    def test_non_mention_triggers_with_proxy(self):
        ok, question = self._gateway(proxy=True).fast_path_ok(
            {"event_id": "3", "sender": "张三", "content": "大家好"})
        self.assertTrue(ok)
        self.assertIn("大家好", question)

    def test_skip_sender_is_filtered(self):
        ok, _ = self._gateway(skip=["abcabcabc"]).fast_path_ok(
            {"event_id": "4", "sender": "abcabcabc", "content": "@智能小助手 你好"})
        self.assertFalse(ok)

    def test_duplicate_event_is_filtered(self):
        self.seen.add("5")
        ok, _ = self._gateway().fast_path_ok(
            {"event_id": "5", "sender": "张三", "content": "@智能小助手 你好"})
        self.assertFalse(ok)

    def test_quoted_context_is_prepended(self):
        ok, question = self._gateway().fast_path_ok(
            {"event_id": "6", "sender": "张三", "content": "@智能小助手 看上面", "quote": True})
        self.assertTrue(ok)
        self.assertTrue(question.startswith("【引用】"))


class SpeakerCountTest(unittest.TestCase):
    def test_counting_question_routes_to_full_count(self):
        with patch.object(chat_tools, "_tool_count_speakers",
                          AsyncMock(return_value="全量统计结果")) as count:
            out = asyncio.run(chat_tools._tool_search_chat(
                {}, {"chat_id": "cid", "question": "今天谁发言最多"}))
        self.assertEqual(out, "全量统计结果")
        count.assert_called_once()

    def test_normal_question_still_uses_rag_search(self):
        with patch.object(chat_tools, "rag_lite_retrieve",
                          AsyncMock(return_value=([], False))) as rag:
            out = asyncio.run(chat_tools._tool_search_chat(
                {}, {"chat_id": "cid", "question": "PlusTable 怎么用"}))
        self.assertIn("没有查到相关消息", out)
        rag.assert_called_once()

    def test_counts_only_today_human_messages(self):
        today = datetime.now().astimezone().date().isoformat()
        yesterday = (datetime.now().astimezone().date()
                     - timedelta(days=1)).isoformat()
        messages = [
            {"sender": "张三", "createTime": f"{today} 10:00:00"},
            {"sender": "张三", "createTime": f"{today} 11:00:00"},
            {"sender": "李四", "createTime": f"{today} 12:00:00"},
            {"sender": "abcabcabc", "createTime": f"{today} 13:00:00"},
            {"sender": "abcabc", "createTime": f"{today} 14:00:00"},
            {"sender": "赵六", "createTime": f"{yesterday} 13:00:00"},
        ]
        roster = ({}, [{"name": "张三"}, {"name": "李四"}, {"name": "赵六"}],
                  [{"name": "abcabcabc"}], True)
        with patch.object(chat_tools, "resolve_full_cid",
                          AsyncMock(return_value="cid-full")), \
                patch.object(chat_tools, "run_dws_json",
                             AsyncMock(return_value={"messages": messages})), \
                patch.object(chat_tools, "_group_roster", AsyncMock(return_value=roster)):
            out = asyncio.run(chat_tools._tool_count_speakers({"chat_id": "cid"}))
        self.assertIn("张三 2 条", out)
        self.assertIn("李四 1 条", out)
        self.assertIn("发言最多】张三（2 条）", out)
        self.assertNotIn("abcabcabc", out)
        self.assertNotIn("abcabc ", out)
        self.assertIn("赵六", out)


class CalculationSandboxTest(unittest.TestCase):
    def test_globals_error_is_actionable(self):
        with self.assertRaises(code_sandbox.CalculationError) as ctx:
            code_sandbox.run("print(globals())")
        self.assertIn("不能访问外部变量", str(ctx.exception))

    def test_datetime_strftime_internal_time_import_not_blocked(self):
        # datetime.date.strftime 内部 PyImport_ImportModule("time") 会借用沙箱
        # 调用帧的 builtins.__import__；用户只 import datetime 时不能被误拒。
        out = code_sandbox.run(
            "import datetime\n"
            "print(datetime.date(2027, 1, 1).strftime('%Y-%m-%d'))")
        self.assertEqual(out, "2027-01-01")

    def test_datetime_strptime_internal_strptime_import_not_blocked(self):
        out = code_sandbox.run(
            "from datetime import datetime\n"
            "print(datetime.strptime('2027-01-01', '%Y-%m-%d').strftime('%Y-%m-%d'))")
        self.assertEqual(out, "2027-01-01")

    def test_user_import_whitelist_still_enforced(self):
        for code, forbidden in (
            ("import time\nprint(1)", "不允许导入 time"),
            ("from os import path\nprint(1)", "不允许导入 os"),
        ):
            with self.assertRaises(code_sandbox.CalculationError) as ctx:
                code_sandbox.run(code)
            self.assertIn(forbidden, str(ctx.exception))

    def test_code_error_suggestion_mentions_allowed_modules(self):
        from app.tools.tool_evidence import classify_tool_failure
        info = classify_tool_failure("计算失败：不允许导入模块 time")
        self.assertEqual(info["kind"], "code_error")
        self.assertIn("datetime", info["suggestion"])
        self.assertIn("不要 import time", info["suggestion"])


class CliTest(unittest.TestCase):
    def test_cli_prints_web_url(self):
        result = {"ok": True, "web_url": MR_URL, "message": "已创建"}
        with patch.object(gitlab_merge_cli, "create_merge_request",
                          AsyncMock(return_value=result)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = asyncio.run(gitlab_merge_cli._run(
                    SimpleNamespace(source="develop", target="uat", title=None)))
        self.assertEqual(code, 0)
        self.assertIn(MR_URL, out.getvalue())

    def test_cli_returns_1_on_error(self):
        with patch.object(gitlab_merge_cli, "create_merge_request",
                          AsyncMock(return_value={"ok": False, "error": "no token"})):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = asyncio.run(gitlab_merge_cli._run(
                    SimpleNamespace(source="develop", target="uat", title=None)))
        self.assertEqual(code, 1)
        self.assertIn("no token", err.getvalue())


if __name__ == "__main__":
    unittest.main()
