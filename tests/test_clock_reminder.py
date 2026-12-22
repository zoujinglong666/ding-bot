# -*- coding: utf-8 -*-
"""打卡定时提醒：08:55 / 18:30 到点往群里发一条打卡入口。

守四件事：
1. 只在「到点后的宽限窗口内」发（`due_slots`），晚到太多就不补发；
2. 每个时刻每个群一天只发一次（落盘记录，重启不重复）；
3. 文案只有一条出口（compose_turn），链接是文字链接、不露明文 URL；
4. 早上说「上班打卡」，晚上说「下班打卡」。

全部 mock 发送，不发真实群消息。
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.clock_reminder import (  # noqa: E402
    DEFAULT_SLOTS, ReminderLedger, due_slots, is_reminder_day,
    parse_slots, slot_is_morning,
)

_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")


def _visible(text: str) -> str:
    return _LINK_TARGET_RE.sub("]", text)


class ParseSlotsTest(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(parse_slots(""), DEFAULT_SLOTS)
        self.assertEqual(parse_slots(None), DEFAULT_SLOTS)
        self.assertEqual(parse_slots("随便写点什么"), DEFAULT_SLOTS)

    def test_valid_list(self) -> None:
        self.assertEqual(parse_slots("08:55,18:30"), ("08:55", "18:30"))
        # 全角逗号、前导零缺失、前后空格都要归一
        self.assertEqual(parse_slots(" 8:55 ，9:05 "), ("08:55", "09:05"))

    def test_invalid_entries_dropped(self) -> None:
        self.assertEqual(parse_slots("25:00,08:55,12:70,abc"), ("08:55",))


class DueSlotsTest(unittest.TestCase):
    SLOTS = ("08:55", "18:30")

    def test_before_slot_not_due(self) -> None:
        self.assertEqual(due_slots(datetime(2026, 12, 15, 8, 54), self.SLOTS), ())
        self.assertEqual(due_slots(datetime(2026, 12, 15, 18, 29), self.SLOTS), ())

    def test_exact_time_due(self) -> None:
        self.assertEqual(due_slots(datetime(2026, 12, 15, 8, 55), self.SLOTS), ("08:55",))
        self.assertEqual(due_slots(datetime(2026, 12, 15, 18, 30), self.SLOTS), ("18:30",))

    def test_grace_window(self) -> None:
        # 宽限 10 分钟：09:05 还在窗口内（重启补发），09:06 就作废
        self.assertEqual(due_slots(datetime(2026, 12, 15, 9, 5), self.SLOTS, 10),
                         ("08:55",))
        self.assertEqual(due_slots(datetime(2026, 12, 15, 9, 6), self.SLOTS, 10), ())
        self.assertEqual(due_slots(datetime(2026, 12, 15, 23, 0), self.SLOTS, 10), ())

    def test_morning_and_evening_slot(self) -> None:
        self.assertTrue(slot_is_morning("08:55"))
        self.assertFalse(slot_is_morning("18:30"))

    def test_weekend_switch(self) -> None:
        sunday = datetime(2026, 12, 20, 8, 55)  # 2026-12-20 是周日
        self.assertTrue(is_reminder_day(sunday, weekdays_only=False))
        self.assertFalse(is_reminder_day(sunday, weekdays_only=True))
        self.assertTrue(is_reminder_day(datetime(2026, 12, 16, 8, 55), weekdays_only=True))


class LedgerTest(unittest.TestCase):
    def test_persist_across_instances(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock_reminder.json"
            now = datetime.now()
            key = ReminderLedger.key(now.date(), "08:55", "cid-a")
            first = ReminderLedger(path)
            self.assertFalse(first.has(key))
            first.mark(key, now)
            self.assertTrue(first.has(key))
            # 新实例（模拟进程重启）读回来仍然是已发
            self.assertTrue(ReminderLedger(path).has(key))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[key][:10],
                             now.date().isoformat())

    def test_broken_file_does_not_crash(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock_reminder.json"
            path.write_text("{不是 json", encoding="utf-8")
            now = datetime.now()
            key = ReminderLedger.key(now.date(), "08:55", "cid-a")
            ledger = ReminderLedger(path)
            self.assertFalse(ledger.has("x"))
            ledger.mark(key, now)
            self.assertTrue(ledger.has(key))


class ClockReminderTickTest(unittest.TestCase):
    @staticmethod
    def _today_at(hour: int, minute: int) -> datetime:
        """用当天日期，避免硬编码日期超出 ledger 保留窗口（测试随真实日期运行）。"""
        return datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)

    def setUp(self) -> None:
        self._old_ledger = getattr(reply_bot, "_CLOCK_LEDGER", None)
        self._tmp = TemporaryDirectory()
        reply_bot._CLOCK_LEDGER = ReminderLedger(
            Path(self._tmp.name) / "clock_reminder.json")

    def tearDown(self) -> None:
        reply_bot._CLOCK_LEDGER = self._old_ledger
        self._tmp.cleanup()

    def _tick(self, now: datetime, chats=("cid-a", "cid-b")):
        sent: list[tuple[str, str]] = []

        async def fake_send(chat_id: str, text: str) -> bool:
            sent.append((chat_id, text))
            return True

        async def go():
            with patch.object(reply_bot, "send_reply", fake_send):
                return await reply_bot.clock_reminder_tick(now=now, chats=list(chats))

        return asyncio.run(go()), sent

    def test_sends_once_to_every_group(self) -> None:
        got, sent = self._tick(self._today_at(8, 55))
        self.assertEqual(sorted(got), ["cid-a", "cid-b"])
        self.assertEqual(len(sent), 2)
        for _, text in sent:
            self.assertIn(reply_bot.ATTENDANCE_DEEPLINK, text)
            self.assertIn(reply_bot.ATTENDANCE_PAGE_URL, text)
            self.assertIn("上班", text)
            # 明文 URL 不能露出来（只在 markdown 链接目标里）
            self.assertNotIn("http", _visible(text))

    def test_second_tick_same_slot_is_idempotent(self) -> None:
        self._tick(self._today_at(8, 55))
        got, sent = self._tick(self._today_at(8, 58))
        self.assertEqual(got, [])
        self.assertEqual(sent, [])

    def test_evening_wording(self) -> None:
        _, sent = self._tick(self._today_at(18, 30), chats=("cid-a",))
        self.assertEqual(len(sent), 1)
        self.assertIn("下班", sent[0][1])

    def test_not_due_does_nothing(self) -> None:
        for now in (self._today_at(8, 54),
                    self._today_at(9, 6),
                    self._today_at(12, 0)):
            got, sent = self._tick(now)
            self.assertEqual((got, sent), ([], []), now)

    def test_failed_send_is_retried_next_tick(self) -> None:
        async def failing_send(chat_id: str, text: str) -> bool:
            return False

        async def go():
            with patch.object(reply_bot, "send_reply", failing_send):
                return await reply_bot.clock_reminder_tick(
                    now=self._today_at(8, 55), chats=["cid-a"])

        self.assertEqual(asyncio.run(go()), [])
        got, sent = self._tick(self._today_at(8, 56), chats=("cid-a",))
        self.assertEqual(got, ["cid-a"])
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
