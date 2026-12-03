import asyncio
import base64
import hmac
from unittest.mock import AsyncMock

import pytest

import bot
import reply_bot as rb


def test_duplicate_display_names_cannot_grant_access(monkeypatch):
    monkeypatch.setattr(rb, "ADMIN_IDS", ["admin"])
    monkeypatch.setattr(rb, "OWNER_IDS", ["admin"])
    monkeypatch.setattr(rb, "ADMIN_NAMES", ["Alice"])
    monkeypatch.setattr(rb, "OWNER_NAMES", ["Alice"])
    for uid in ("member", ""):
        assert not rb.is_owner("Alice", uid)
        assert not rb.is_admin(uid, "Alice")
        assert rb.tool_denied("read_doc", {}, {"sender": "Alice", "sender_id": uid})
    assert rb.is_admin("admin", "new name")


def test_doc_shortcut_checks_access_before_search(monkeypatch):
    search = AsyncMock()
    monkeypatch.setattr(rb, "_tool_search_drive", search)
    monkeypatch.setattr(rb, "ADMIN_IDS", [])
    answer = asyncio.run(rb.maybe_answer_doc_link("g", "Alice", "把员工手册链接发我"))
    assert "管理员" in answer
    search.assert_not_awaited()


@pytest.mark.parametrize("age,valid,status", [(0, True, 200), (0, False, 401), (3601, True, 401)])
def test_callback_signature_and_dedup(monkeypatch, age, valid, status):
    now = 1700000000
    stamp = str((now - age) * 1000)
    sig = base64.b64encode(hmac.digest(b"test", (stamp + "\ntest").encode(), "sha256")).decode()
    req = AsyncMock()
    req.headers = {"timestamp": stamp, "sign": sig if valid else ""}
    req.read.return_value = b'{"msgId":"unique"}'
    worker = AsyncMock()
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "CALLBACK_SECRET", "test")
    monkeypatch.setattr(bot, "process_message", worker)
    monkeypatch.setattr(bot, "processed_msg_ids", bot.OrderedDict())
    async def check():
        for _ in range(2):
            assert (await bot.handle_callback(req)).status == status
        await asyncio.sleep(0)
    asyncio.run(check())
    assert worker.await_count == int(status == 200)
