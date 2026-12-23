# -*- coding: utf-8 -*-
"""时间措辞 → 具体日期区间：唯一归属点。

2026-12-23 线上缺陷（trace t335e94f9）：用户问「我最近有什么日程」，意图模型给出
slots.time=最近、计划里写的是 search_calendar{time=最近}；但工具契约只声明了
date/days，`time` 在契约校验点被当成模型幻觉丢掉，工具按默认口径只查了今天，
答复变成「今天没有日程，需要我帮你查明天吗」——用户要的区间被静默窄化（漏答，违反 I2）。

根因不是关键词写漏了，而是「用户的时间说法 → 具体日期区间」这个判断**没有归属层**：
换算散在工具实现的分支（today/tomorrow/后天）、提示词里的参数说明（PLANNER_TOOL_HINTS）
和契约 desc 三处，口径还不一致。现在只有这一处实现：

- 词表受控（不是自由文本匹配），认不出来就返回 None，由调用方如实报错，不猜；
- 区间措辞（最近/本周/本月/未来N天）自带窗口；单日措辞（今天/明天/某天）可叠加显式 days；
- 措辞与 days 冲突时**以措辞为准**：用户的说法不能被模型给的数字猜窄；
- 「最近」= 今天起 7 天（含今天与明天），这是日程语境下的默认窗口，可被 days 覆盖成
  更小的区间（但不会被更小的数字静默收窄）。

同口径的兄弟实现：群发言计数/谁没发言/红包统计的「统计单日锚点」统一读
`day_offset`（此前三处各写了一份词表，已在 2026-12-23 收敛）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

RECENT_DAYS = 7    # 「最近/近期」的默认窗口（含今天）
MAX_DAYS = 14      # 单次查询的最大跨度（日历接口的既有上限）
DEFAULT_DAYS = 1

# 单日措辞 → 相对今天的偏移。顺序有意义：先匹配更具体的说法。
_SINGLE_DAY_OFFSETS: tuple[tuple[str, int], ...] = (
    ("后天", 2), ("明天", 1), ("明日", 1), ("tomorrow", 1), ("次日", 1),
    ("前天", -2), ("昨天", -1), ("昨日", -1), ("yesterday", -1),
    ("今天", 0), ("今日", 0), ("当天", 0), ("today", 0),
)

# 「未来/接下来/近 N 天」这类带数字的区间说法（先于「最近」匹配，否则「最近3天」会退化成 7 天）
_N_DAYS_RE = re.compile(r"(?:未来|接下来|近|最近)\s*(\d{1,3}|[一二两三四五六七八九十]+)\s*天")
_ISO_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_SLASH_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
_MONTH_DAY_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?")
_CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(text: str) -> int | None:
    """中文数字 → 整数（支持 一..九 与 十/十X/X十/X十X；认不出返回 None）。"""
    s = str(text or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" not in s:
        return _CN_DIGITS.get(s)
    head, _, tail = s.partition("十")
    tens = 1 if head == "" else _CN_DIGITS.get(head)
    ones = 0 if tail == "" else _CN_DIGITS.get(tail)
    if tens is None or ones is None:
        return None
    return tens * 10 + ones


@dataclass(frozen=True)
class TimeRange:
    """一个具体的时间区间：起始日 + 天数（含首尾）。

    `truncated=True` 表示用户要的跨度超过单次查询上限（MAX_DAYS），这里只覆盖了
    前一段——调用方必须把这件事说出来，不能让「没查到」被当成「没有」。
    """

    start: date
    days: int = DEFAULT_DAYS
    label: str = ""
    truncated: bool = False

    @property
    def end(self) -> date:
        return self.start + timedelta(days=self.days - 1)

    def text(self) -> str:
        """人类可读的区间文本（工具输出与答复里都写实际查到的区间）。"""
        if self.days <= 1:
            return self.start.isoformat()
        return f"{self.start.isoformat()} 至 {self.end.isoformat()}"


def _span(start: date, days: int, label: str = "") -> TimeRange:
    """按单次查询上限裁剪区间；被裁剪时打 truncated 标记（调用方要如实说明）。"""
    if days <= MAX_DAYS:
        return TimeRange(start, days, label)
    return TimeRange(start, MAX_DAYS, label, truncated=True)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _days_in_month(day: date) -> int:
    if day.month == 12:
        return 31
    return (day.replace(month=day.month + 1, day=1) - day).days


def _days_in_year(day: date) -> int:
    return 366 if (day.year % 4 == 0 and (day.year % 100 != 0 or day.year % 400 == 0)) else 365


def _parse_calendar_date(text: str, base: date) -> date | None:
    """从文本里解析具体日期（YYYY-MM-DD / YYYY/MM/DD / M月D日）。"""
    for pattern in (_ISO_RE, _SLASH_RE):
        m = pattern.match(text)
        if m:
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
    m = _MONTH_DAY_RE.search(text)
    if m:
        try:
            return date(base.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return None


def _resolve_range_word(text: str, base: date) -> TimeRange | None:
    """区间措辞 → 区间（自带窗口，不受 days 影响）。"""
    if "最近" in text or "近期" in text or "recent" in text:
        return _span(base, RECENT_DAYS, text)
    if "本周" in text or "这周" in text or "this_week" in text:
        start = base - timedelta(days=base.weekday())
        return _span(start, 7, text)
    if "下周" in text or "next_week" in text:
        start = base - timedelta(days=base.weekday()) + timedelta(days=7)
        return _span(start, 7, text)
    if "上周" in text or "last_week" in text:
        start = base - timedelta(days=base.weekday()) - timedelta(days=7)
        return _span(start, 7, text)
    if "上个月" in text or "上月" in text or "last_month" in text:
        start = _month_start(_month_start(base) - timedelta(days=1))
        return _span(start, _days_in_month(start), text)
    if "下个月" in text or "下月" in text or "next_month" in text:
        start = _month_start(_month_start(base) + timedelta(days=32))
        return _span(start, _days_in_month(start), text)
    if "本月" in text or "这个月" in text or "this_month" in text:
        start = _month_start(base)
        return _span(start, _days_in_month(start), text)
    if "今年" in text or "this_year" in text:
        start = base.replace(month=1, day=1)
        return _span(start, _days_in_year(start), text)
    if "去年" in text or "last_year" in text:
        start = base.replace(month=1, day=1, year=base.year - 1)
        return _span(start, _days_in_year(start), text)
    return None


# 「统计哪一天」的单日锚点：前天/昨天/今天这类明确措辞。
# 群发言计数、谁没发言、红包统计都按这一份口径（此前各自写了一份词表）。
# 顺序有意义：先命中的说法生效；区间说法（本周/最近）在这套口径里没有单日含义，
# 按今天处理（与旧行为一致）。
_ANCHOR_OFFSETS: tuple[tuple[str, int], ...] = (
    ("前天", -2), ("昨天", -1), ("昨日", -1), ("今天", 0), ("今日", 0),
    ("当天", 0), ("本周", 0), ("最近", 0),
)


def day_offset(expr: str) -> int | None:
    """时间措辞 → 相对今天的单日偏移（负数=过去）；说不清的说法返回 None。

    「统计/看某一天」这类口径用它：区间说法（本周/最近）在单日统计里没有更具体的
    含义，按今天处理；完全认不出来时由调用方决定默认那天（默认今天）。
    """
    text = str(expr or "").strip()
    if not text:
        return None
    for word, offset in _ANCHOR_OFFSETS:
        if word in text:
            return offset
    return None


# 时间措辞词表（唯一定义处）：单日锚点 + 区间说法 + 「最新/目前/现在」这类指代。
# match_word() 取最靠左的命中词（内容语义层的 time_ref 观测字段用它）。
TIME_WORDS: tuple[str, ...] = (
    "前天", "昨天", "今日", "今天", "当天", "明天", "明日", "后天",
    "最近", "近期", "本周", "这周", "上周", "本月", "这个月", "上个月", "下个月", "下月",
    "今年", "去年", "最新", "目前", "现在",
)


def match_word(expr: str) -> str:
    """文本里命中的第一个时间措辞；没有命中返回空串。

    左侧优先、同一位置按 TIME_WORDS 的先后匹配——与旧的 `re.search` 口径一致。
    """
    text = str(expr or "")
    for index in range(len(text)):
        for word in TIME_WORDS:
            if text.startswith(word, index):
                return word
    return ""


#: 宿槽归一（query_fragments）从原句里抽 slots.time 用的措辞词表。
#: 顺序即匹配优先级（先匹配到的先算），沿用旧口径逐字不变——
#: 这里抽的是「用户原话里的时间词」，与上面的区间/单日解析表用途不同，故单列。
SLOT_TIME_WORDS: tuple[str, ...] = (
    "今天", "昨天", "前天", "明天", "明日", "后天", "本周", "这周",
    "上周", "本月", "这个月", "上个月", "今年", "去年", "最近", "近期",
)


def resolve(expr: str = "", days: int | None = None,
            today: date | None = None) -> TimeRange | None:
    """把时间说法解析成具体区间。

    - `expr`：受控说法（今天/明天/最近/本周/2026-12-25…）；空表示调用方没给时间。
    - `days`：显式天数。单日说法可叠加（今天 + days=3 = 今天起三天）；
      区间说法自带窗口，不被更小的 days 静默收窄。
    - 返回 None 表示认不出来——调用方必须如实报错，不许猜一个默认区间当答案。
    """
    base = today or date.today()
    text = str(expr or "").strip().replace(" ", "").replace("　", "")
    if not text:
        return _span(base, days or DEFAULT_DAYS)
    low = text.lower()

    # 1) 具体日期
    parsed = _parse_calendar_date(text, base)
    if parsed is not None:
        return _span(parsed, days or DEFAULT_DAYS, text)

    # 2) 未来/最近 N 天
    m = _N_DAYS_RE.search(text)
    if m:
        count = _cn_to_int(m.group(1))
        if count:
            return _span(base, count, text)

    # 3) 区间措辞（自带窗口）
    ranged = _resolve_range_word(low, base)
    if ranged is not None:
        return ranged

    # 4) 单日措辞
    for word, offset in _SINGLE_DAY_OFFSETS:
        if word in low:
            return _span(base + timedelta(days=offset), days or DEFAULT_DAYS, text)
    return None
