# -*- coding: utf-8 -*-
"""属性测试（第二批）：队列 / 生命周期 / 状态守恒 / 幂等。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import message_delivery as md  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402

MAX = 25


class TestWorkerProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.integers(min_value=1, max_value=5), st.integers(min_value=0, max_value=4))
    def test_single_exception_never_strands_queue(self, total: int, fail_at: int) -> None:
        fail_at = min(fail_at, total - 1)
        handled: list[int] = []

        async def run() -> None:
            old_lock, old_busy, old_pending = rb.state_lock, set(rb.busy_convs), rb.group_pending
            old_handle, old_send = rb.handle_event, rb.send_reply
            rb.state_lock = asyncio.Lock()
            rb.busy_convs.clear()
            rb.group_pending = {}
            chat = "cidPROP"

            async def fake_handle(evt, q):
                if q == fail_at:
                    raise RuntimeError("simulated")
                handled.append(q)

            async def fake_send(chat_id, text):
                return True

            rb.handle_event, rb.send_reply = fake_handle, fake_send
            rb.group_pending[chat] = deque([
                ({"conversation_id": chat}, i) for i in range(total) if i != fail_at])
            queue: asyncio.Queue = asyncio.Queue()
            task = asyncio.create_task(rb.worker(queue))
            try:
                await queue.put(({"conversation_id": chat}, fail_at))
                for _ in range(400):
                    await asyncio.sleep(0.005)
                    if len(handled) == total - 1:
                        break
                self.assertEqual(sorted(handled), [i for i in range(total) if i != fail_at])
                self.assertNotIn(chat, rb.busy_convs)
                self.assertNotIn(chat, rb.group_pending)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                rb.state_lock, rb.busy_convs, rb.group_pending = old_lock, old_busy, old_pending
                rb.handle_event, rb.send_reply = old_handle, old_send

        asyncio.run(run())


class TestCardAndTaskProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.lists(st.text(min_size=1, max_size=8), min_size=1, max_size=5),
           st.sampled_from([None, "BAD", "A", "B"]))
    def test_card_resolution_is_pure_and_total(self, options: list[str], opt) -> None:
        # 契约：ctx 为空时 opt 原样透传；无 opt 则返回 (None, None)；
        # 关键不变量是「解析无副作用」——挂起状态不能被解析动作消费掉。
        pend = {"options": options, "original": "请问？"}
        before = dict(pend)
        first = rb._resolve_card_selection({}, pend, opt)
        second = rb._resolve_card_selection({}, pend, opt)
        self.assertEqual(first, second)
        self.assertEqual(pend, before)
        if opt:
            self.assertEqual(first[0], opt)
            self.assertIsNotNone(first[1])
        else:
            self.assertEqual(first, (None, None))

    @settings(deadline=None)
    @given(st.integers(min_value=0, max_value=20))
    def test_background_tasks_are_bounded_and_released(self, n: int) -> None:
        async def run() -> None:
            async def noop():
                return None

            before = len(rb._BG_TASKS)
            tasks = [rb.spawn(noop(), name=f"prop-{i}") for i in range(n)]
            self.assertGreaterEqual(len(rb._BG_TASKS), before + n)
            await asyncio.gather(*tasks)
            await asyncio.sleep(0)
            self.assertLessEqual(len(rb._BG_TASKS), before)

        asyncio.run(run())


class TestStateBoundProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.integers(min_value=0, max_value=500))
    def test_history_trim_is_fifo_and_bounded(self, n: int) -> None:
        old, old_max = rb.histories, rb.HISTORY_MAX_KEYS
        try:
            rb.histories = {f"c{i}": rb.deque([("q", "a")]) for i in range(n)}
            rb._trim_histories()
            self.assertLessEqual(len(rb.histories), old_max)
            self.assertEqual(list(rb.histories),
                             [f"c{i}" for i in range(max(0, n - old_max), n)])
        finally:
            rb.histories, rb.HISTORY_MAX_KEYS = old, old_max

    @settings(deadline=None)
    @given(st.lists(st.booleans(), min_size=1, max_size=8))
    def test_partial_chunk_success_marks_scope(self, results: list[bool]) -> None:
        # 默认群必须登记为 cid：本地安全门禁禁止「非空但未识别的群」回退到默认群，
        # 否则测试会按已废弃的串群行为断言发送成功。
        with patch.object(md, "ROBOT_WEBHOOK", "https://x.invalid?access_token=t"), \
                patch.object(md, "EXTRA_GROUP_DELIVERIES", {}), \
                patch.object(md, "_DEFAULT_CONFIG", SimpleNamespace(chat_id="cid")), \
                patch.object(md, "_split_text", return_value=["chunk"] * len(results)), \
                patch.object(md, "_post_chunk", side_effect=results):
            md._SCOPE_SENT.clear()
            token = md.bind_send_scope("prop-scope")
            try:
                ok = asyncio.run(md.send_reply("cid", "hello"))
            finally:
                md.reset_send_scope(token)
        self.assertEqual(ok, all(results))
        self.assertEqual(md.scope_has_sent("prop-scope") if any(results) else False,
                         any(results))

    @settings(deadline=None)
    @given(st.integers(min_value=0, max_value=6))
    def test_gateway_reused_until_config_changes(self, changes: int) -> None:
        old_bound, old_cache, old_key = rb._bound_group, rb._gateway_cache, rb._gateway_key
        try:
            rb._gateway_cache, rb._gateway_key = None, None
            rb._bound_group = "cid0"
            first = rb._inbound_gateway()
            for i in range(changes):
                rb._bound_group = f"cid{i + 1}"
                self.assertIsNot(first, rb._inbound_gateway())
                first = rb._inbound_gateway()
                self.assertIs(first, rb._inbound_gateway())
        finally:
            rb._bound_group, rb._gateway_cache, rb._gateway_key = old_bound, old_cache, old_key


class TestContextIsolationProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.integers(min_value=1, max_value=8))
    def test_trace_data_default_never_shared(self, n: int) -> None:
        import contextvars

        async def one():
            ctx = contextvars.copy_context()
            return ctx.run(rb._trace_ctx)

        async def run():
            contexts = await asyncio.gather(*(one() for _ in range(n)))
            self.assertEqual(len({id(c) for c in contexts}), n)

        asyncio.run(run())


class TestLivenessProperties(unittest.TestCase):
    @settings(max_examples=1, deadline=None)
    @given(st.sampled_from([1]))
    def test_recall_listener_restarts_after_idle(self, seconds: int) -> None:
        class FakeProc:
            def __init__(self):
                self.stdout = self
                self.stderr = self
                self.returncode = None

            async def readline(self):
                await asyncio.sleep(3600)
                return b""

        async def run():
            with patch.dict(os.environ, {"RECALL_IDLE_RESTART": str(seconds)}), \
                    patch.object(rb, "find_dws", return_value=["dws"]), \
                    patch("asyncio.create_subprocess_exec", AsyncMock(return_value=FakeProc())), \
                    patch.object(rb, "_kill_proc", AsyncMock()) as kill:
                try:
                    await asyncio.wait_for(rb.run_recall_listener("cidPROP"),
                                           timeout=seconds * 2 + 1)
                except TimeoutError:
                    pass
                self.assertGreaterEqual(kill.await_count, 1)

        asyncio.run(run())


class TestTempFileProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.text(alphabet="abc123", min_size=1, max_size=10))
    def test_inbound_image_uses_tempdir_and_cleans_up(self, media_id: str) -> None:
        seen: dict[str, str] = {}
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 200

        async def fake_dws(args, timeout=0):
            path = args[args.index("--output") + 1]
            seen["path"] = path
            with open(path, "wb") as f:
                f.write(png)
            return "ok"

        async def fake_resolve(cid):
            return "cidFULL"

        async def fake_vision(role, messages=None, timeout=0):
            return "描述"

        evt = {"content": f"[图片](mediaId={media_id})", "message_id": "m",
               "conversation_id": "cidX"}
        with patch.object(rb, "run_dws", fake_dws), \
                patch.object(rb, "resolve_full_cid", fake_resolve), \
                patch.object(rb.vision_tools, "describe_image",
                             AsyncMock(return_value=None)), \
                patch.object(rb, "_langchain_text", fake_vision):
            self.assertIsNotNone(asyncio.run(rb.describe_inbound_image(evt)))
        path = seen["path"]
        self.assertTrue(path.startswith(tempfile.gettempdir()))
        self.assertFalse(Path(path).exists())


if __name__ == "__main__":
    unittest.main()
