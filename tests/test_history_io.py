# -*- coding: utf-8 -*-
"""回归：会话历史异步落盘/内存裁剪，入站图片写临时目录而非 cwd。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot as rb  # noqa: E402


class TestHistoryFlush(unittest.TestCase):
    """批次3：record_history 只标脏，flush 才落盘；内存按上限裁剪。"""

    def test_record_marks_dirty_not_write(self) -> None:
        old_hist = rb.histories
        old_dirty = rb._HISTORY_DIRTY
        try:
            rb.histories = {}
            rb._HISTORY_DIRTY = False
            with patch.object(rb, "_write_history_snapshot") as writer:
                rb.record_history("cidA", "问题", "回答", "张三")
                writer.assert_not_called()  # 不在调用方同步落盘
                self.assertTrue(rb._HISTORY_DIRTY)
            # flush 会把快照交给线程池写盘
            with patch.object(rb, "_write_history_snapshot") as writer:
                asyncio.run(rb.flush_histories())
                writer.assert_called_once()
                self.assertFalse(rb._HISTORY_DIRTY)
        finally:
            rb.histories = old_hist
            rb._HISTORY_DIRTY = old_dirty

    def test_flush_noop_when_clean(self) -> None:
        old_dirty = rb._HISTORY_DIRTY
        try:
            rb._HISTORY_DIRTY = False
            with patch.object(rb, "_write_history_snapshot") as writer:
                self.assertFalse(asyncio.run(rb.flush_histories()))
                writer.assert_not_called()
        finally:
            rb._HISTORY_DIRTY = old_dirty

    def test_trim_fifo(self) -> None:
        old_hist, old_max = rb.histories, rb.HISTORY_MAX_KEYS
        try:
            rb.HISTORY_MAX_KEYS = 3
            rb.histories = {f"c{i}": rb.deque([("q", "a")]) for i in range(5)}
            rb._trim_histories()
            self.assertEqual(list(rb.histories), ["c2", "c3", "c4"])
        finally:
            rb.histories, rb.HISTORY_MAX_KEYS = old_hist, old_max


class TestInboundImageTempDir(unittest.TestCase):
    """批次3：图片下载落到私有临时目录，不污染 cwd。"""

    def test_uses_temp_dir_and_cleans_up(self) -> None:
        captured: dict[str, str] = {}
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 200

        async def fake_run_dws(args, timeout=0):
            out = args[args.index("--output") + 1]
            captured["path"] = out
            with open(out, "wb") as f:
                f.write(png)
            return "ok"

        async def fake_resolve(cid: str) -> str:
            return "cidFULL"

        async def fake_vision(role, messages=None, timeout=0):
            return "一张测试图片"

        evt = {"content": "[图片](mediaId=mid-1)", "message_id": "m1",
               "conversation_id": "cidX"}
        with patch.object(rb, "resolve_full_cid", fake_resolve), \
                patch.object(rb, "run_dws", fake_run_dws), \
                patch.object(rb.vision_tools, "describe_image",
                             AsyncMock(return_value=None)), \
                patch.object(rb, "_langchain_text", fake_vision):
            text = asyncio.run(rb.describe_inbound_image(evt))

        self.assertEqual(text, "一张测试图片")
        path = captured["path"]
        self.assertTrue(path.startswith(tempfile.gettempdir()),
                        f"应落在临时目录，实际 {path}")
        self.assertFalse(path.startswith(os.path.abspath(".")),
                         "不应写进 cwd")
        self.assertFalse(os.path.exists(os.path.dirname(path)),
                         "临时目录应在结束后清理")


if __name__ == "__main__":
    unittest.main()
