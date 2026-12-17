# -*- coding: utf-8 -*-
"""回归：worker 异常不丢队列、撤回权限、联系方式脱敏、SSRF、分片投递去重。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import directory_tools as dt  # noqa: E402
from app.runtime import message_delivery as md  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core import web_fetch as wf  # noqa: E402


class TestWorkerQueueDrain(unittest.TestCase):
    """P0-1：单条消息异常后，排队消息必须继续消费，状态必须清理。"""

    def test_exception_does_not_strand_pending(self) -> None:
        async def run() -> None:
            old_lock = rb.state_lock
            old_busy = set(rb.busy_convs)
            old_pending = rb.group_pending
            old_handle, old_reply = rb.handle_event, rb.send_reply
            handled: list[str] = []
            rb.state_lock = asyncio.Lock()
            rb.busy_convs.clear()
            rb.group_pending = {}
            chat = "cidP0TEST"

            async def fake_handle(evt, q):
                if q == "boom":
                    raise RuntimeError("simulated failure")
                handled.append(q)

            async def fake_send(chat_id, text):
                return True

            rb.handle_event = fake_handle
            rb.send_reply = fake_send
            rb.group_pending[chat] = deque([({"conversation_id": chat}, "queued")])
            queue: asyncio.Queue = asyncio.Queue()
            task = asyncio.create_task(rb.worker(queue))
            try:
                await queue.put(({"conversation_id": chat}, "boom"))
                for _ in range(200):
                    await asyncio.sleep(0.01)
                    if ("queued" in handled and chat not in rb.group_pending
                            and chat not in rb.busy_convs):
                        break
                self.assertIn("queued", handled)
                self.assertNotIn(chat, rb.busy_convs)
                self.assertNotIn(chat, rb.group_pending)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                rb.state_lock = old_lock
                rb.busy_convs = old_busy
                rb.group_pending = old_pending
                rb.handle_event, rb.send_reply = old_handle, old_reply

        asyncio.run(run())


class TestRecallPermission(unittest.TestCase):
    """P0-2：主人/机器人自己的撤回不提醒，普通成员撤回应提醒。"""

    def test_owner_and_robot_filtered(self) -> None:
        with patch.object(rb, "OWNER_NAMES", ["张三"]), \
                patch.object(rb, "OWNER_IDS", ["oid1"]), \
                patch.object(rb, "ROBOT_NAME", "智能小助手"):
            self.assertFalse(rb._should_notify_recall({"recaller": "张三"}))
            self.assertFalse(rb._should_notify_recall(
                {"recaller": "随便", "recallerId": "oid1"}))
            self.assertFalse(rb._should_notify_recall({"recaller": "智能小助手"}))
            self.assertTrue(rb._should_notify_recall({"recaller": "李四"}))


class TestContactPrivacy(unittest.TestCase):
    """P0-3：非 owner 只拿到公开字段，敏感字段不外发。"""

    def test_private_fields_hidden(self) -> None:
        people = [{"name": "张三"}]
        profiles = {"张三": {
            "orgTitle": "工程师", "depts": [{"deptName": "开发组"}],
            "jobNumber": "001", "orgAuthEmail": "a@b.com", "orgUserId": "u1",
        }}
        full = "\n".join(dt._format_contact_lines(people, profiles))
        public = "\n".join(dt._format_contact_lines(people, profiles, include_private=False))
        self.assertIn("邮箱", full)
        self.assertIn("工号", full)
        self.assertIn("userId", full)
        self.assertIn("张三", public)
        self.assertIn("工程师", public)
        self.assertIn("开发组", public)
        for secret in ("邮箱", "工号", "userId"):
            self.assertNotIn(secret, public)


class TestSSRF(unittest.TestCase):
    """P0-6：字面量/混合解析/resolver/重定向四层都要拦截。"""

    def test_private_literal(self) -> None:
        _, err = asyncio.run(wf.assert_public_url("http://127.0.0.1/x"))
        self.assertIn("私网", err)

    def test_mixed_dns_rejected(self) -> None:
        fake_infos = [
            (2, 1, 6, "", ("1.1.1.1", 0)),
            (2, 1, 6, "", ("127.0.0.1", 0)),
        ]
        with patch.object(wf.socket, "getaddrinfo", return_value=fake_infos):
            _, err = asyncio.run(wf.assert_public_url("http://evil.example/x"))
        self.assertIn("私网", err)

    def test_resolver_rejects_mixed(self) -> None:
        class _Base:
            async def resolve(self, host, port=0, family=None):
                return [{"host": "1.1.1.1"}, {"host": "10.0.0.1"}]

            async def close(self):
                pass

        resolver = wf._PublicResolver()
        resolver._base = _Base()
        with self.assertRaises(OSError):
            asyncio.run(resolver.resolve("evil.example"))

    def test_redirect_to_private_rejected(self) -> None:
        class _Resp:
            def __init__(self, status, headers=None):
                self.status = status
                self.headers = headers or {}

            def release(self):
                pass

        class _Session:
            def __init__(self, resps):
                self.resps = list(resps)

            async def get(self, url, **kw):
                return self.resps.pop(0)

        async def fake_assert(url):
            return ("parsed", "" if "127.0.0.1" not in url else "域名解析到私网或保留地址，拒绝访问")

        with patch.object(wf, "assert_public_url", fake_assert):
            session = _Session([_Resp(302, {"Location": "http://127.0.0.1/secret"})])
            with self.assertRaises(ValueError):
                asyncio.run(wf._open_public(session, "https://ok.example/a"))


class TestSendScopePartial(unittest.TestCase):
    """P1-10：长回复部分分片成功，也算本请求已投递，避免兜底重复发送。"""

    def test_partial_success_marks_scope(self) -> None:
        with patch.object(md, "ROBOT_WEBHOOK", "https://example.invalid?access_token=abc"), \
                patch.object(md, "EXTRA_GROUP_DELIVERIES", {}), \
                patch.object(md, "_split_text", return_value=["a", "b"]), \
                patch.object(md, "_post_chunk", side_effect=[True, False]):
            md._SCOPE_SENT.clear()
            token = md.bind_send_scope("test-scope")
            try:
                # 2026-12-08：空 chat_id 明确走默认群；非空未识别 ID 已改为拒绝投递。
                ok = asyncio.run(md.send_reply("", "hello world"))
            finally:
                md.reset_send_scope(token)
            self.assertFalse(ok)
            self.assertTrue(md.scope_has_sent("test-scope"))


if __name__ == "__main__":
    unittest.main()
