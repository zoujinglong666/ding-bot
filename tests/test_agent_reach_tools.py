# -*- coding: utf-8 -*-
"""Agent Reach 对接回归：CLI 缺失、渠道目录校验、JSON 契约、错误码与安全边界。

这些用例全部用假 CLI / 假目录，不联网、不启动真实子进程、不发群消息。
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import agent_reach_tools as reach  # noqa: E402
from app.tools import tool_evidence  # noqa: E402


CATALOG = {
    "schema_version": 1,
    "ok": True,
    "channels": [
        {
            "name": "github",
            "actions": [
                {
                    "name": "search",
                    "usage": "agent-reach github search <query> [--limit LIMIT]",
                    "params": [
                        {"name": "query", "required": True, "type": "str"},
                        {"name": "limit", "required": False, "type": "int"},
                    ],
                    "backends": ["gh", "api"],
                    "public_web": [],
                },
                {
                    "name": "read",
                    "usage": "agent-reach github read <target>",
                    "params": [{"name": "target", "required": True, "type": "str"}],
                    "backends": [],
                    "public_web": [],
                },
            ],
        },
        {
            "name": "web",
            "actions": [
                {
                    "name": "search",
                    "usage": "agent-reach web search <query> [--backend B]",
                    "params": [{"name": "query", "required": True, "type": "str"}],
                    "backends": ["tavily"],
                    "public_web": ["jina"],
                }
            ],
        },
        {
            "name": "bilibili",
            "actions": [
                {
                    "name": "subtitle",
                    "usage": "agent-reach bilibili subtitle <target> [--lang LANG]",
                    "params": [
                        {"name": "target", "required": True, "type": "str"},
                        {"name": "lang", "required": False, "type": "str"},
                    ],
                    "backends": ["bili"],
                    "public_web": [],
                }
            ],
        },
    ],
}


def _envelope(**kw) -> str:
    base = {
        "schema_version": 1,
        "ok": True,
        "channel": "github",
        "action": "search",
        "backend": "api",
        "items": [],
        "meta": {"elapsed_ms": 12, "attempts": []},
        "error": None,
    }
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


class _AsyncTestCase(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)


class TestCliDiscovery(_AsyncTestCase):
    def setUp(self) -> None:
        reach.reset_catalog_cache()

    def test_missing_cli_says_install_not_no_content(self) -> None:
        """CLI 未安装必须如实说「未安装 + 安装命令」，不能伪装成查不到内容。"""
        def _raise():
            raise reach.AgentReachNotFound("未检测到 agent-reach 命令")

        with patch.object(reach, "find_agent_reach", _raise):
            text = self.run_async(reach._tool_agent_reach({"channel": "github"}, {}))
        self.assertTrue(text.startswith(reach.FAIL_PREFIX), text)
        self.assertIn("未检测到 agent-reach", text)

    def test_real_message_carries_install_hint(self) -> None:
        with patch.object(reach.shutil, "which", return_value=None), \
                patch.object(reach.Path, "home", return_value=Path("C:/definitely-not-exist")):
            with self.assertRaises(reach.AgentReachNotFound) as ctx:
                reach.find_agent_reach()
        self.assertIn("uv tool install", str(ctx.exception))

    def test_catalog_timeout_is_failure(self) -> None:
        """channels 目录读不到时不能继续猜动作。"""
        with patch.object(reach, "_run_cli", new=AsyncMock(return_value=("", 124, True))):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "query": "python"}, {}))
        self.assertTrue(text.startswith(reach.FAIL_PREFIX), text)
        self.assertIn("超时", text)


class TestUrlRead(_AsyncTestCase):
    def test_private_url_rejected_before_cli(self) -> None:
        with patch.object(reach, "_run_cli", new=AsyncMock()) as cli:
            text = self.run_async(reach._tool_agent_reach(
                {"url": "http://127.0.0.1:8080/a"}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("私网", text)
        cli.assert_not_awaited()

    def test_public_url_formats_single_item(self) -> None:
        payload = _envelope(
            action="read", channel="xiaohongshu", backend="browser",
            items=[{"title": "笔记标题", "url": "https://example.com/p/1",
                    "author": "作者A", "published_at": "2026-12-01",
                    "text": "正文内容", "raw": None}])
        with patch.object(reach, "assert_public_url", new=AsyncMock(return_value=(None, ""))), \
                patch.object(reach, "_run_cli", new=AsyncMock(return_value=(payload, 0, False))) as cli:
            text = self.run_async(reach._tool_agent_reach(
                {"url": "https://example.com/p/1"}, {}))
        argv = cli.await_args.args[0]
        self.assertEqual(argv[:2], ["read", "https://example.com/p/1"])
        self.assertIn("笔记标题", text)
        self.assertIn("https://example.com/p/1", text)
        self.assertIn("正文内容", text)

    def test_url_with_explicit_action_keeps_action(self) -> None:
        """给了渠道+动作时，url 是必填参数的值，不能退回通用 read。

        事故形态：用户要 B 站视频字幕，模型传 url+bilibili+subtitle，
        若走通用 read 只能拿到简介，字幕永远拿不到。
        """
        payload = _envelope(channel="bilibili", action="subtitle", backend="bili",
                            items=[{"title": "字幕", "url": None, "text": "1\n00:00:01 你好",
                                    "author": None, "published_at": None, "raw": None}])
        with patch.object(reach, "assert_public_url", new=AsyncMock(return_value=(None, ""))), \
                patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli", new=AsyncMock(return_value=(payload, 0, False))) as cli:
            text = self.run_async(reach._tool_agent_reach(
                {"url": "https://example.com/v/1", "channel": "bilibili",
                 "action": "subtitle", "lang": "en"}, {}))
        argv = cli.await_args.args[0]
        self.assertEqual(argv[:3], ["bilibili", "subtitle", "https://example.com/v/1"])
        self.assertIn("--lang", argv)
        self.assertEqual(argv[argv.index("--lang") + 1], "en")
        self.assertIn("你好", text)

    def test_unexpected_filter_is_rejected(self) -> None:
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "action": "search", "query": "x",
                 "city": "深圳"}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("city", text)


class TestReadUrlInfo(_AsyncTestCase):
    """URL 摘要用的探测：平台归属由 agent-reach 自己路由，本仓库不维护域名表。"""

    URL = "https://www.bilibili.com/video/BV11EyFzKEWv"

    def test_video_channel_reports_missing_transcript(self) -> None:
        read = _envelope(channel="bilibili", action="read", backend="bili",
                         items=[{"title": "视频标题", "text": "一句话简介",
                                 "url": None, "author": None,
                                 "published_at": None, "raw": None}])
        need_login = _envelope(ok=False, channel="bilibili", action="subtitle",
                               items=[],
                               error={"code": "NEED_LOGIN",
                                      "message": "Bilibili is not logged in",
                                      "hint": "run agent-reach login bilibili"})
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli",
                             new=AsyncMock(side_effect=[(read, 0, False),
                                                        (need_login, 1, False)])):
            info = self.run_async(reach.read_url_info(self.URL))
        self.assertEqual(info["platform"], "bilibili")
        self.assertTrue(info["video"])
        self.assertFalse(info["transcript"])
        self.assertIn("一句话简介", info["text"])
        self.assertIn("登录", info["note"])
        # 提示必须能直接给用户看：不能带内部失败前缀
        self.assertNotIn(reach.FAIL_PREFIX, info["note"])

    def test_transcript_replaces_description(self) -> None:
        read = _envelope(channel="bilibili", action="read",
                         items=[{"title": "视频标题", "text": "一句话简介"}])
        sub = _envelope(channel="bilibili", action="subtitle", backend="bili",
                        items=[{"title": "字幕", "text": "00:00:01 大家好"}])
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli",
                             new=AsyncMock(side_effect=[(read, 0, False),
                                                        (sub, 0, False)])) as cli:
            info = self.run_async(reach.read_url_info(self.URL))
        self.assertTrue(info["transcript"])
        self.assertIn("大家好", info["text"])
        self.assertEqual(info["note"], "")
        self.assertEqual(cli.await_args.args[0][:2], ["bilibili", "subtitle"])

    def test_generic_channel_is_not_a_platform(self) -> None:
        """未命中具体平台时返回空 platform，让调用方回到普通网页抓取。"""
        read = _envelope(channel="web", action="read", items=[])
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli",
                             new=AsyncMock(return_value=(read, 0, False))):
            info = self.run_async(reach.read_url_info("https://example.com/a"))
        self.assertEqual(info["platform"], "")
        self.assertFalse(info["video"])

    def test_cli_missing_is_a_quiet_miss(self) -> None:
        def _raise(*_a, **_kw):
            raise reach.AgentReachNotFound("未检测到 agent-reach 命令")

        with patch.object(reach, "_run_cli", _raise):
            info = self.run_async(reach.read_url_info("https://example.com/a"))
        self.assertEqual(info["error"], "cli_missing")
        self.assertEqual(info["platform"], "")
        self.assertEqual(info["text"], "")


class TestCatalogValidation(_AsyncTestCase):
    def test_unknown_channel_lists_available(self) -> None:
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "tiktok", "query": "x"}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("github", text)
        self.assertIn("web", text)

    def test_unknown_action_lists_actions(self) -> None:
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "action": "comments", "query": "x"}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("search", text)

    def test_management_command_rejected(self) -> None:
        """channel=login 之类的管理命令不能被当成只读渠道执行。"""
        with patch.object(reach, "_run_cli", new=AsyncMock()) as cli, \
                patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "login", "query": "github"}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("管理命令", text)
        cli.assert_not_awaited()

    def test_query_leading_dash_rejected(self) -> None:
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "query": "--limit"}, {}))
        self.assertIn("参数校验失败", text)

    def test_missing_channel_hint(self) -> None:
        text = self.run_async(reach._tool_agent_reach({}, {}))
        self.assertIn("参数校验失败", text)
        self.assertIn("channel", text)


class TestBuildArgs(unittest.TestCase):
    def _entry(self, action: str) -> dict:
        for ch in CATALOG["channels"]:
            if ch["name"] == "github":
                for act in ch["actions"]:
                    if act["name"] == action:
                        return act
        raise AssertionError(action)

    def test_required_positional_and_optional_flags(self) -> None:
        argv = reach._build_args(
            self._entry("search"), channel="github", action="search",
            query="python 爬虫", limit=5, backend="api", timeout=60.0)
        self.assertEqual(
            argv, ["github", "search", "python 爬虫", "--limit", "5",
                   "--backend", "api", "--timeout", "60"])

    def test_backend_not_declared_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            reach._build_args(
                self._entry("search"), channel="github", action="search",
                query="x", limit=None, backend="selenium", timeout=60.0)

    def test_public_web_backend_allowed(self) -> None:
        entry = CATALOG["channels"][1]["actions"][0]
        argv = reach._build_args(
            entry, channel="web", action="search", query="x",
            limit=None, backend="public-web", timeout=30.0)
        self.assertEqual(argv, ["web", "search", "x", "--backend", "public-web",
                                "--timeout", "30"])

    def test_multi_required_reports_usage(self) -> None:
        entry = {"name": "x", "usage": "agent-reach x y <a> <b>",
                 "params": [{"name": "a", "required": True},
                            {"name": "b", "required": True}]}
        with self.assertRaises(ValueError) as ctx:
            reach._build_args(entry, channel="x", action="y", query="v",
                              limit=None, backend="", timeout=60.0)
        self.assertIn("多个参数", str(ctx.exception))

    def test_query_without_slot_is_not_silently_dropped(self) -> None:
        entry = {"name": "x", "usage": "agent-reach x y",
                 "params": [{"name": "limit", "required": False}]}
        with self.assertRaises(ValueError):
            reach._build_args(entry, channel="x", action="y", query="关键词",
                              limit=None, backend="", timeout=60.0)


class TestResultFormatting(_AsyncTestCase):
    def test_search_success_lists_items(self) -> None:
        payload = _envelope(items=[
            {"title": "结果一", "url": "https://a.example/1", "text": "摘要一",
             "author": None, "published_at": None, "raw": None},
            {"title": "结果二", "url": "https://a.example/2", "text": "摘要二",
             "author": None, "published_at": None, "raw": None},
        ])
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli", new=AsyncMock(return_value=(payload, 0, False))):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "action": "search", "query": "python"}, {}))
        self.assertIn("结果一", text)
        self.assertIn("结果二", text)
        self.assertIn("来源 api", text)

    def test_empty_result_is_stated_not_filled(self) -> None:
        payload = _envelope(items=[])
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli", new=AsyncMock(return_value=(payload, 0, False))):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "action": "search", "query": "zzz"}, {}))
        self.assertIn("0 条", text)
        self.assertIn("不要编造", text)

    def test_non_json_output_is_failure(self) -> None:
        with patch.object(reach, "read_catalog", new=AsyncMock(return_value=CATALOG)), \
                patch.object(reach, "_run_cli",
                             new=AsyncMock(return_value=("Traceback ...", 1, False))):
            text = self.run_async(reach._tool_agent_reach(
                {"channel": "github", "action": "search", "query": "x"}, {}))
        self.assertTrue(text.startswith(reach.FAIL_PREFIX), text)

    def test_error_codes_map_to_actions(self) -> None:
        cases = {
            "NEED_LOGIN": "agent-reach login github",
            "NEED_SETUP": "agent-reach add github",
            "PLATFORM_BLOCKED": "人工验证",
            "RATE_LIMITED": "限流",
            "TIMEOUT": "超时",
            "BUSY": "排队",
            "NOT_FOUND": "没有找到",
        }
        for code, expect in cases.items():
            text = reach._format_error("github", "search",
                                       {"code": code, "message": "m", "hint": "h"})
            self.assertTrue(text.startswith(reach.FAIL_PREFIX), (code, text))
            self.assertIn(expect, text)

    def test_bad_input_is_param_error(self) -> None:
        text = reach._format_error("github", "search",
                                   {"code": "BAD_INPUT", "message": "缺参数",
                                    "hint": "usage: ..."})
        self.assertTrue(text.startswith("参数校验失败"), text)

    def test_upstream_broken_is_plain_chinese(self) -> None:
        text = reach._format_error("github", "search",
                                   {"code": "UPSTREAM_BROKEN", "message": "HTTP 502",
                                    "hint": "Do not retry in a loop."})
        self.assertTrue(text.startswith(reach.FAIL_PREFIX), text)
        self.assertIn("HTTP 502", text)
        self.assertIn("暂时不可用", text)
        # 上游 hint 是写给 agent 的英文，不能原样丢给用户
        self.assertNotIn("Do not retry", text)

    def test_argv_is_list_not_shell_string(self) -> None:
        """关键词含空格/引号也只作为单个 argv 参数，绝不拼命令行字符串。"""
        captured: dict = {}

        class _Proc:
            returncode = 0

            async def communicate(self):
                return b'{"ok": true, "items": []}', b""

            def kill(self):
                self.returncode = -9

            async def wait(self):
                return self.returncode

        async def _fake_exec(*cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return _Proc()

        with patch.object(reach, "find_agent_reach", return_value=["agent-reach"]), \
                patch.object(reach.asyncio, "create_subprocess_exec", _fake_exec):
            text = self.run_async(reach._run_cli(
                ["github", "search", 'python "a b" $(rm -rf /)'], 10))

        self.assertEqual(captured["cmd"][0], "agent-reach")
        self.assertEqual(captured["cmd"][3], 'python "a b" $(rm -rf /)')
        self.assertNotIn("shell", captured["kwargs"])
        self.assertEqual(text[0], '{"ok": true, "items": []}')
        self.assertEqual(text[1], 0)


class TestEvidenceWiring(unittest.TestCase):
    def test_reach_failure_is_not_evidence(self) -> None:
        text = f"{reach.FAIL_PREFIX}：github 需要登录"
        self.assertTrue(tool_evidence._tool_failed(text))
        self.assertFalse(tool_evidence._evidence_ok(text))

    def test_reach_success_source_registered(self) -> None:
        self.assertIn("agent_reach", tool_evidence.TOOL_SOURCES)

    def test_tool_registry_entry(self) -> None:
        from app.runtime import reply_bot
        spec = reply_bot.TOOL_REGISTRY.get("agent_reach")
        self.assertIsNotNone(spec)
        self.assertIs(spec["run"], reach._tool_agent_reach)
        self.assertTrue(callable(spec.get("cache")))
        key, ttl = spec["cache"]({"channel": "GitHub", "query": "Py"}, {})
        self.assertEqual(key[0], "reach")
        self.assertGreater(ttl, 0)

    def test_intent_whitelist_includes_reach(self) -> None:
        from app.agent_core.intent_layer import INTENT_TOOLS
        self.assertIn("agent_reach", INTENT_TOOLS["web_search"])
        self.assertIn("agent_reach", INTENT_TOOLS["knowledge"])

    def test_intent_tools_subset_of_registry(self) -> None:
        from app.runtime import reply_bot
        from app.agent_core.intent_layer import INTENT_TOOLS
        for intent, tools in INTENT_TOOLS.items():
            unknown = set(tools) - set(reply_bot.TOOL_REGISTRY)
            self.assertFalse(unknown, f"{intent} 白名单里有未注册工具：{unknown}")


class TestNoShellUsage(unittest.TestCase):
    def test_module_never_uses_shell_true(self) -> None:
        source = Path(reach.__file__).read_text(encoding="utf-8")
        self.assertNotIn("shell=True", source)
        self.assertNotIn("create_subprocess_shell", source)


if __name__ == "__main__":
    unittest.main()
