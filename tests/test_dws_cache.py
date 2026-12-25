# -*- coding: utf-8 -*-
"""DWS 读缓存回归：只读白名单、写/未知直通、失败不缓存、写后按族失效、同 key 单飞。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.integrations import dws_client as dws  # noqa: E402


class DwsReadCacheTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        dws.clear_dws_cache()
        dws.DWS_CACHE_ENABLED = True

    async def asyncTearDown(self) -> None:
        dws.clear_dws_cache()
        dws.DWS_CACHE_ENABLED = True

    def _recorder(self, payload: str = '{"ok":true,"data":{"n":1}}',
                  ok: bool = True):
        calls: list[list[str]] = []

        async def fake_exec(args, timeout, stdin_text):
            calls.append(list(args))
            return payload, ok

        return calls, fake_exec

    async def test_read_command_cached_and_second_call_skips_cli(self) -> None:
        calls, fake = self._recorder()
        cmd = ["contact", "user", "search", "--query", "张三", "-f", "json"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            first = await dws.run_dws_json(cmd)
            second = await dws.run_dws_json(cmd)
        self.assertEqual(first, {"ok": True, "data": {"n": 1}})
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)

    async def test_raw_run_dws_and_json_share_one_cache(self) -> None:
        calls, fake = self._recorder('{"ok":true,"data":{"files":[]}}')
        cmd = ["drive", "+search", "--query", "周报", "-f", "json"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            raw = await dws.run_dws(cmd)
            parsed = await dws.run_dws_json(cmd)
        self.assertIn('"files"', raw)
        self.assertEqual(parsed.get("data"), {"files": []})
        self.assertEqual(len(calls), 1)

    async def test_write_and_unknown_commands_never_cached(self) -> None:
        calls, fake = self._recorder('{"ok":true}')
        cmds = [
            ["chat", "+messages-send", "--as", "user", "--group", "g",
             "--text", "hi", "-f", "json", "--yes"],
            ["todo", "+assign", "--to", "张三", "--task", "写周报", "-f", "json", "--yes"],
            ["oa", "approval", "approve", "--instance-id", "i", "--task-id", "t",
             "-f", "json", "--yes"],
            ["calendar", "+book", "--title", "会", "--yes"],
            ["some-unknown", "verb"],
        ]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            for cmd in cmds:
                before = len(calls)
                await dws.run_dws_json(cmd)
                await dws.run_dws_json(cmd)
                self.assertEqual(len(calls) - before, 2, cmd)

    async def test_error_timeout_and_stdin_never_cached(self) -> None:
        cmd = ["contact", "dept", "get-info", "--dept-id", "1", "-f", "json"]
        # JSON 错误响应（stdout 非空但 success=false / error 非空）
        for payload in ('{"success":false,"error":"denied"}',
                        '{"error":{"message":"permission denied"}}',
                        "not-json-error"):
            dws.clear_dws_cache()
            calls, fake = self._recorder(payload)
            with patch.object(dws, "_exec_dws", side_effect=fake):
                await dws.run_dws(cmd)
                await dws.run_dws(cmd)
            self.assertEqual(len(calls), 2, payload)
        # 超时（空输出 + ok=False）
        dws.clear_dws_cache()
        calls, fake = self._recorder("", ok=False)
        with patch.object(dws, "_exec_dws", side_effect=fake):
            self.assertEqual(await dws.run_dws(cmd), "")
            self.assertEqual(await dws.run_dws(cmd), "")
        self.assertEqual(len(calls), 2)
        # stdin_text 非空（写/长文本）一律不缓存
        dws.clear_dws_cache()
        calls, fake = self._recorder()
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws(cmd, stdin_text="body")
            await dws.run_dws(cmd, stdin_text="body")
        self.assertEqual(len(calls), 2)

    async def test_write_invalidates_only_related_family(self) -> None:
        calls, fake = self._recorder()
        contact = ["contact", "user", "search", "--query", "张三", "-f", "json"]
        chat_read = ["chat", "+chat-messages", "--group", "g", "--limit", "5", "-f", "json"]
        send = ["chat", "+messages-send", "--as", "user", "--group", "g",
                "--text", "hi", "-f", "json", "--yes"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(contact)
            await dws.run_dws_json(chat_read)
            self.assertEqual(len(calls), 2)
            # 发电消息：chat 读缓存失效，contact 缓存保留
            await dws.run_dws_json(send)
            self.assertEqual(len(calls), 3)
            await dws.run_dws_json(contact)
            self.assertEqual(len(calls), 3)
            await dws.run_dws_json(chat_read)
            self.assertEqual(len(calls), 4)

    async def test_write_timeout_still_invalidates_family(self) -> None:
        calls: list[list[str]] = []
        mode = {"ok": True}

        async def fake_exec(args, timeout, stdin_text):
            calls.append(list(args))
            return ('{"ok":true}' if mode["ok"] else ""), mode["ok"]

        agenda = ["calendar", "+agenda", "--start", "s", "--end", "e", "-f", "json"]
        book = ["calendar", "+book", "--title", "会", "--yes"]
        with patch.object(dws, "_exec_dws", side_effect=fake_exec):
            await dws.run_dws_json(agenda)
            self.assertEqual(len(calls), 1)
            mode["ok"] = False  # 写操作超时，服务端结果未知
            self.assertEqual(await dws.run_dws(book), "")
            self.assertEqual(len(calls), 2)
            await dws.run_dws_json(agenda)
            self.assertEqual(len(calls), 3)

    async def test_dry_run_write_does_not_invalidate(self) -> None:
        calls, fake = self._recorder('{"ok":true,"dry_run":true}')
        agenda = ["calendar", "+agenda", "--start", "s", "--end", "e", "-f", "json"]
        dry_book = ["calendar", "+book", "--title", "会", "--dry-run"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(agenda)
            await dws.run_dws_json(dry_book)
            await dws.run_dws_json(agenda)
        self.assertEqual(len(calls), 2)

    async def test_ttl_expiry_refetches(self) -> None:
        calls, fake = self._recorder()
        cmd = ["contact", "dept", "get-info", "--dept-id", "7", "-f", "json"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(cmd)
            self.assertEqual(len(calls), 1)
            # 把缓存条目的过期时间拨到过去（不碰全局 clock）
            for k, item in list(dws.DWS_READ_CACHE._data.items()):
                if isinstance(item, tuple):
                    dws.DWS_READ_CACHE._data[k] = (0.0, item[1])
            await dws.run_dws_json(cmd)
        self.assertEqual(len(calls), 2)

    async def test_concurrent_same_key_runs_cli_once(self) -> None:
        calls = 0
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_exec(args, timeout, stdin_text):
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return '{"ok":true,"data":{"n":9}}', True

        cmd = ["contact", "dept", "get-info", "--dept-id", "8", "-f", "json"]

        async def one():
            return await dws.run_dws_json(cmd)

        with patch.object(dws, "_exec_dws", side_effect=fake_exec):
            t1 = asyncio.create_task(one())
            await started.wait()
            t2 = asyncio.create_task(one())
            await asyncio.sleep(0)
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)
        self.assertEqual(calls, 1)
        self.assertEqual(r1, r2)
        self.assertEqual(r1.get("data"), {"n": 9})

    async def test_clear_and_replay_reset_isolate_cache(self) -> None:
        calls, fake = self._recorder()
        cmd = ["contact", "user", "get-self", "-f", "json"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(cmd)
            self.assertEqual(len(calls), 1)
            dws.clear_dws_cache()
            await dws.run_dws_json(cmd)
            self.assertEqual(len(calls), 2)
            # 回放器每回合重置运行时状态时必须一并清掉 DWS 读缓存
            from app.agent_core.replay import runner
            runner._reset_runtime_state()
            await dws.run_dws_json(cmd)
            self.assertEqual(len(calls), 3)

    async def test_disabled_flag_bypasses_cache(self) -> None:
        calls, fake = self._recorder()
        cmd = ["contact", "user", "get-self", "-f", "json"]
        dws.DWS_CACHE_ENABLED = False
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(cmd)
            await dws.run_dws_json(cmd)
        self.assertEqual(len(calls), 2)

    def test_read_and_write_tables_never_overlap(self) -> None:
        for prefix, _family, _ttl in dws._DWS_READ_COMMANDS:
            self.assertEqual(dws._dws_write_families(list(prefix)), (), prefix)
        for prefix, _families in dws._DWS_WRITE_INVALIDATES:
            self.assertIsNone(dws._dws_read_rule(list(prefix)), prefix)
        # 典型写命令必须直通
        for cmd in (
            ["chat", "+messages-send", "--as", "user", "--group", "g"],
            ["calendar", "+book", "--title", "会"],
            ["oa", "approval", "approve", "--instance-id", "i"],
            ["oa", "approval", "create-instance", "--request", "{}"],
            ["attendance", "approve", "leave-submit"],
        ):
            self.assertIsNone(dws._dws_read_rule(cmd), cmd)

    async def test_cache_stats_observable(self) -> None:
        calls, fake = self._recorder()
        cmd = ["contact", "dept", "list-children", "--ids", "1", "-f", "json"]
        with patch.object(dws, "_exec_dws", side_effect=fake):
            await dws.run_dws_json(cmd)
            await dws.run_dws_json(cmd)
        stats = dws.dws_cache_stats()
        self.assertIn("[DWS-CACHE]", stats)
        self.assertIn("hits=1", stats)
        self.assertIn("misses=1", stats)


if __name__ == "__main__":
    unittest.main()
