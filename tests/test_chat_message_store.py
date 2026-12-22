# -*- coding: utf-8 -*-
"""chat_messages 幂等写入回归：事件流与历史补偿重复投递只落一行、保留原消息时间。"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import log_store  # noqa: E402


class ChatMessageStoreFragment(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._orig_db = log_store.DB_PATH
        self._orig_init = log_store._INITIALIZED
        log_store.DB_PATH = Path(self._tmp.name) / "agent_logs.sqlite"
        log_store._INITIALIZED = False
        log_store._ensure_schema()

    def tearDown(self) -> None:
        log_store.flush(timeout=5)
        log_store.DB_PATH = self._orig_db
        log_store._INITIALIZED = self._orig_init
        self._tmp.cleanup()

    def _rows(self, mid: str) -> list[tuple]:
        conn = sqlite3.connect(str(log_store.DB_PATH))
        try:
            return conn.execute(
                "SELECT ts, content FROM chat_messages WHERE message_id=? ORDER BY id",
                (mid,)).fetchall()
        finally:
            conn.close()

    def test_duplicate_message_id_inserted_once_keeps_first_ts(self) -> None:
        base = {
            "conversation_id": "cid-store-p0",
            "sender": "邹京龙",
            "sender_id": "oid-zjl",
            "message_id": "dup-mid-1",
            "content": "查询百家姓中的第1个和第3个姓氏的人员",
        }
        log_store.append_chat_message({**base, "ts": "2026-12-21T19:33:00.000"})
        log_store.flush(timeout=5)
        # 补偿/重复投递更晚到达：不得再插一行，也不得改写原消息时间
        log_store.append_chat_message({**base, "ts": "2026-12-21T19:45:00.000"})
        log_store.flush(timeout=5)
        rows = self._rows("dup-mid-1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "2026-12-21T19:33:00.000")
        self.assertEqual(rows[0][1], base["content"])

    def test_catchup_message_keeps_original_timestamp(self) -> None:
        from app.runtime import reply_bot

        cid = "cid-store-catchup"
        msg = {
            "messageId": "catchup-ts-1",
            "sender": "邹京龙",
            "senderId": "oid-zjl",
            "text": "@智能小助手 查一下构建",
            "createdAt": "2026-12-21 19:40:00",
        }
        with patch.object(reply_bot, "is_robot_mention", return_value=True), \
                patch.object(reply_bot, "fast_path_ok",
                             return_value=(True, "查一下构建")), \
                patch.object(reply_bot, "mark_message_seen", return_value=True), \
                patch.object(reply_bot, "mark_content_seen", return_value=True), \
                patch.object(reply_bot, "enqueue_event"):
            reply_bot._process_catchup_messages(cid, [msg], object())
        log_store.flush(timeout=5)
        rows = self._rows("catchup-ts-1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "2026-12-21T19:40:00.000")


if __name__ == "__main__":
    unittest.main()
