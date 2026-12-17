# -*- coding: utf-8 -*-
"""打卡提醒的排期与去重记录。

为什么单独一层：08:55 / 18:30 是**配置里的固定时刻**，不是语义判断——
不需要模型，也不需要关键词。这一层只回答三个确定性问题：

1. 现在落在哪个提醒时刻的窗口里（`due_slots`）；
2. 这个时刻该显示「上班打卡」还是「下班打卡」（`slot_is_morning`）；
3. 这个时刻这个群今天是否已经发过（`ReminderLedger`，落盘，重启不重复）。

文案拼接与真实发送不在这里：发送仍然只有 `reply_bot.compose_turn` 一个出口，
本模块保持纯逻辑，便于单测（不依赖网络与群配置）。

宽限窗口（grace）的意义：进程重启或网络抖动后在几分钟内补发；
超过宽限（例如 10:30 才重启）就当这次错过，避免「半夜补发白天的打卡提醒」。
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

# 默认时刻：早上上班前 5 分钟、晚上下班前/后。
DEFAULT_SLOTS: tuple[str, ...] = ("08:55", "18:30")
# 12 点之前视为「上班」，之后视为「下班」。只用于选文案，不参与任何判定。
NOON_HOUR = 12
# 记录保留天数：只需覆盖「今天是否发过」，多留一天方便排查。
LEDGER_KEEP_DAYS = 2

_SLOT_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_slots(raw: str | None) -> tuple[str, ...]:
    """解析 `CLOCK_REMINDER_TIMES`（如 "08:55,18:30"）。

    非法项直接丢弃（不是猜、也不是纠错）；全空或全非法时回落默认时刻，
    避免配错一个逗号就把提醒彻底关掉却没人发现。
    """
    slots: list[str] = []
    for part in str(raw or "").replace("，", ",").split(","):
        m = _SLOT_RE.match(part.strip())
        if not m:
            continue
        hour, minute = int(m.group(1)), int(m.group(2))
        if 0 <= hour < 24 and 0 <= minute < 60:
            slots.append(f"{hour:02d}:{minute:02d}")
    return tuple(dict.fromkeys(slots)) or DEFAULT_SLOTS


def _slot_start(now: datetime, slot: str) -> datetime:
    hour, minute = (int(x) for x in slot.split(":"))
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def slot_is_morning(slot: str) -> bool:
    """该时刻属于「上班打卡」还是「下班打卡」。"""
    return int(str(slot).split(":")[0]) < NOON_HOUR


def is_reminder_day(now: datetime, weekdays_only: bool) -> bool:
    """周末是否也提醒：默认每天提醒，只有显式配置才只认周一到周五。"""
    return not weekdays_only or now.weekday() < 5


def due_slots(now: datetime, slots: tuple[str, ...] | list[str],
              grace_minutes: int = 10) -> tuple[str, ...]:
    """当前落在宽限窗口内的提醒时刻（可能是 0 个、1 个，极端情况 2 个）。"""
    grace = timedelta(minutes=max(0, int(grace_minutes)))
    due: list[str] = []
    for slot in slots:
        start = _slot_start(now, slot)
        if start <= now <= start + grace:
            due.append(slot)
    return tuple(due)


class ReminderLedger:
    """「某天某时刻某群已发过」的落盘记录：进程重启不会重复提醒。

    写穿透（每次 mark 立即落盘）：提醒一天只发两次，IO 成本可忽略，
    换来的是「发完立刻崩溃也不会重复发」。
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._keys: dict[str, str] = self._load()

    def _load(self) -> dict[str, str]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items()}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._keys, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as exc:  # 落盘失败不应中断发送
            print(f"[CLOCK-REMINDER] 记录写入失败: {type(exc).__name__}: {exc}")

    @staticmethod
    def key(day: date | str, slot: str, chat_id: str) -> str:
        d = day.isoformat() if isinstance(day, date) else str(day)
        return f"{d}#{slot}#{chat_id}"

    def has(self, key: str) -> bool:
        return key in self._keys

    def mark(self, key: str, now: datetime | None = None) -> None:
        self._keys[key] = (now or datetime.now()).isoformat(timespec="seconds")
        self._prune()
        self._save()

    def _prune(self) -> None:
        """只保留最近几天的键，避免文件无限增长。"""
        keep = {(datetime.now() - timedelta(days=i)).date().isoformat()
                for i in range(LEDGER_KEEP_DAYS + 1)}
        self._keys = {k: v for k, v in self._keys.items()
                      if k.split("#", 1)[0] in keep}
