# -*- coding: utf-8 -*-
"""请假流程的纯逻辑层：把「一句话 → 请假方案 → 确认」压到最少轮次。

线上反馈的两个痛点：
1. 慢且要问好几遍。用户说「我明天请一天病假」之后，还要被连环追问类型、
   时间、事由、代理人、入职日期；每问一次，提交工具都要把模板、表单结构、
   服务端时长、提交前校验、流程预演全部重跑一遍。
2. 不能带证明。病假通常要拍照上传病假条，但原来的实现完全不填图片控件
   （DDPhotoField），只能提交一张没有证明的单子。

本模块只做纯逻辑，不碰 dws：
- parse_leave_request：从一句中文里抽出假期类型 / 起止时间 / 半天 / 事由；
- 草稿（draft）存取：预览与确认之间复用，确认时不必重算；
- 默认值：常见假期有默认事由，入职日期与职务代理人按用户记住，少问一句。

时间口径对齐钉钉请假表单：按小时计（事假/病假/调休）用 HH:mm；
按天计用日期；按半天计用「日期 上午/下午」。
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta

# ==================== 假期类型 ====================

# 顺序重要：先匹配更长的词，避免「陪产假」被「产假」抢走
LEAVE_TYPES: tuple[str, ...] = (
    "大促值班调休", "财务调休", "产检假", "陪产假", "流产假", "育儿假",
    "哺乳假", "探亲假", "工伤假", "年休假", "病假", "事假", "年假",
    "调休", "补休", "婚假", "丧假", "产假", "休假", "请假",
)

# 表单里不一定有这些名字，统一就近归一（模板没有的会在提交时被拒绝并提示）
TYPE_ALIASES: dict[str, str] = {
    "年休假": "年假",
    "补休": "调休",
    "值班调休": "大促值班调休",
    "病休": "病假",
    "看病": "病假",
}


def normalize_leave_type(raw: str) -> str:
    """把用户说法归一到规范假期名；「请假/休假」保持原样表示「还没说哪种」。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in TYPE_ALIASES:
        return TYPE_ALIASES[text]
    for name in LEAVE_TYPES:
        if text == name:
            return TYPE_ALIASES.get(name, name)
    # 用户可能说「请个病假」「年休假」
    for name in LEAVE_TYPES:
        if name in text and len(name) >= 2:
            return TYPE_ALIASES.get(name, name)
    return text


def detect_leave_type(text: str) -> str:
    """从整句里找假期类型；只说「请假」时返回空串（需要用户补一句）。"""
    t = str(text or "")
    for name in LEAVE_TYPES:
        if name in t:
            if name in ("请假", "休假"):
                continue
            return TYPE_ALIASES.get(name, name)
    return ""


def default_reason(leave_type: str) -> str:
    """没写事由时的默认值：只在预览里展示，用户可改。"""
    return {
        "病假": "身体不适，需就医休息",
        "事假": "个人事务",
        "年假": "个人休假",
        "调休": "加班调休",
        "大促值班调休": "大促值班调休",
        "财务调休": "财务调休",
        "婚假": "办理婚事",
        "丧假": "家中丧事",
        "产假": "产假",
        "陪产假": "陪产",
        "育儿假": "育儿",
        "产检假": "产检",
        "流产假": "休养",
        "工伤假": "工伤治疗",
        "探亲假": "探亲",
        "哺乳假": "哺乳",
    }.get(leave_type, "个人事务")


# ==================== 时间解析 ====================

_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
           "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

_DATE_RE = re.compile(
    r"(?P<ymd>\d{4}\s*[-/]\s*\d{1,2}\s*[-/]\s*\d{1,2})"
    r"|(?P<md>\d{1,2}\s*月\s*\d{1,2}\s*[日号]?)"
    r"|(?P<dn>(?<!\d)\d{1,2}\s*[日号](?!\d))"
    r"|(?P<rel>大后天|后天|明天|明日|今天|今日)"
    r"|(?P<week>(?:下|本|这)?(?:周|星期|礼拜)[一二三四五六日天])"
)
# 必须带「时:分」或「N点」，避免把「3天」误当成 3 点
_TIME_RE = re.compile(
    r"(?P<period>上午|下午|晚上|中午|早上)?\s*"
    r"(?P<h>\d{1,2})(?::(?P<m>[0-5]\d)|点(?P<m2>[0-5]?\d)?分?)(?!天)"
)
_DURATION_RE = re.compile(r"(?P<n>\d+|[一二两三四五六七八九十])\s*(?:天|日)(?:假)?")
_HALF_DAY_RE = re.compile(r"半天|半日")

# 默认作息：与钉钉请假单里常见的 09:00~18:30 对齐（8 小时）
DAY_START = (9, 0)
DAY_END = (18, 30)
MORNING_END = (12, 0)
AFTERNOON_START = (14, 0)


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def _at(day: date, hm: tuple[int, int]) -> datetime:
    return datetime(day.year, day.month, day.day, hm[0], hm[1])


def _weekday_date(now: datetime, token: str) -> date | None:
    m = re.fullmatch(r"(下|本|这)?(?:周|星期|礼拜)([一二三四五六日天])", token)
    if not m:
        return None
    target = _WEEKDAY[m.group(2)]
    base = now.date()
    if m.group(1) == "下":
        monday = base - timedelta(days=base.weekday()) + timedelta(days=7)
        return monday + timedelta(days=target)
    delta = (target - base.weekday()) % 7
    return base + timedelta(days=delta)


def _parse_date_token(token: str, now: datetime) -> date | None:
    token = token.strip()
    rel = {"今天": 0, "今日": 0, "明天": 1, "明日": 1, "后天": 2, "大后天": 3}
    if token in rel:
        return now.date() + timedelta(days=rel[token])
    m = re.fullmatch(r"(\d{4})\s*[-/]\s*(\d{1,2})\s*[-/]\s*(\d{1,2})", token)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", token)
    if m:
        return _safe_date(now.year, int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"(\d{1,2})\s*[日号]", token)
    if m:
        # 「9号」按本月理解；已过去的日期顺延到下个月（请假不会请到过去）
        day = _safe_date(now.year, now.month, int(m.group(1)))
        if day and day < now.date():
            month = now.month + 1
            year = now.year + (1 if month > 12 else 0)
            day = _safe_date(year, month if month <= 12 else 1, int(m.group(1)))
        return day
    return _weekday_date(now, token)


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    out, last = [], 0
    for start, end in sorted(spans):
        if start > last:
            out.append(text[last:start])
        out.append(" ")
        last = max(last, end)
    out.append(text[last:])
    return "".join(out)


_REASON_STOPWORDS = (
    "帮我", "给我", "我要", "我想", "想要", "请个", "请一下", "提个", "报个",
    "申请", "提交", "麻烦", "谢谢", "辛苦了", "一下", "请",
    "因为", "由于", "然后", "另外", "顺便", "记得", "帮我弄", "走个", "走一下",
    "上午", "下午", "中午", "晚上", "早上", "我们", "我本人", "我",
    "从", "到", "至", "开始", "结束", "一共",
    "改成", "改为", "改到", "换到", "换成", "那就", "那就改成", "直接", "还是",
    "请成", "调成", "调整成",
    # 补字段时说的这两个词不是请假事由
    "入职日期", "入职时间", "职务代理人", "代理人", "入职",
)


def _extract_reason(text: str) -> str:
    """事由：删掉已识别的时间/类型/时长后剩下的自然语言片段。"""
    rest = text
    rest = _HALF_DAY_RE.sub(" ", rest)
    rest = _DURATION_RE.sub(" ", rest)
    rest = _DATE_RE.sub(" ", rest)
    rest = _TIME_RE.sub(" ", rest)
    for name in LEAVE_TYPES:
        rest = rest.replace(name, " ")
    for word in _REASON_STOPWORDS:
        rest = rest.replace(word, " ")
    rest = re.sub(r"[，,。.!！?？、；;：:（）()\[\]【】\"'“”‘’]", " ", rest)
    rest = re.sub(r"\s+", "", rest)
    # 只剩「了/的/吧/呢/啊/呀」这类语气词时不算事由
    rest = re.sub(r"^(?:了|的|吧|呢|啊|呀|哦|嗯)+", "", rest)
    rest = re.sub(r"(?:了|吧|呢|啊|呀|哦|嗯)+$", "", rest)
    return rest[:40]


def _times_in(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """返回 [(hour, minute, period_label)]；同时把命中的区间加进 spans。"""
    out: list[tuple[int, int, str]] = []
    for m in _TIME_RE.finditer(text):
        hour = int(m.group("h"))
        minute = int(m.group("m") or m.group("m2") or 0)
        period = m.group("period") or ""
        if (period in ("下午", "晚上") or period == "中午") and hour < 12:
            hour += 12
        if hour > 23 or minute > 59:
            continue
        out.append((hour, minute, period))
        spans.append((m.start(), m.end()))
    return out


_DATE_TOKEN_RE = re.compile(
    r"\d{4}\s*[-/]\s*\d{1,2}\s*[-/]\s*\d{1,2}"
    r"|\d{1,2}\s*月\s*\d{1,2}"
    r"|(?<!\d)\d{1,2}\s*[日号](?!\d)"
    r"|大后天|后天|明天|明日|今天|今日"
    r"|(?:下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]")


def has_date(text: str) -> bool:
    """句子里是否出现明确日期。

    用来区分「改成后天下午」（改日期）和「改成下午」（只改时段）——
    parse_leave_request 对后者会拿今天兜底，直接用会把日期改错。
    """
    return bool(_DATE_TOKEN_RE.search(str(text or "")))


def parse_leave_request(text: str, now: datetime | None = None) -> dict:
    """解析一句话里的请假要素；缺的字段留空，由草稿/追问补齐。

    返回：leave_type, start, end, start_date, end_date, period, half_day, reason。
    start/end 统一为 "YYYY-MM-DD HH:MM"，便于按模板单位再格式化。
    """
    raw = str(text or "").strip()
    now = now or datetime.now()
    spans: list[tuple[int, int]] = []
    days: list[date] = []
    for m in _DATE_RE.finditer(raw):
        day = _parse_date_token(m.group(0), now)
        if day:
            days.append(day)
            spans.append((m.start(), m.end()))
    times = _times_in(raw, spans)

    period = ""
    for token in ("上午", "下午", "中午", "晚上", "早上"):
        if token in raw:
            period = "下午" if token in ("下午", "中午") else (
                "晚上" if token == "晚上" else "上午")
            break
    half_day = bool(_HALF_DAY_RE.search(raw))
    duration_match = _DURATION_RE.search(_strip_spans(raw, list(spans)))
    duration_days = 0
    if duration_match:
        raw_n = duration_match.group("n")
        duration_days = int(raw_n) if raw_n.isdigit() else _CN_NUM.get(raw_n, 0)

    start_day = days[0] if days else (now.date() if (times or period or duration_days) else None)
    end_day = days[1] if len(days) > 1 else None

    if times:
        h1, m1, p1 = times[0]
        if len(times) > 1:
            h2, m2, _ = times[1]
        elif duration_days and duration_days > 1:
            h2, m2 = h1, m1
        else:
            h2, m2 = (MORNING_END if h1 < 12 else DAY_END)
        start_dt = _at(start_day or now.date(), (h1, m1))
        end_dt = _at(end_day or start_day or now.date(), (h2, m2))
        if end_dt <= start_dt:
            end_dt = _at(start_day or now.date(), DAY_END)
        result_half = half_day and h2 <= 12
        return {
            "leave_type": detect_leave_type(raw),
            "start": _fmt(start_dt),
            "end": _fmt(end_dt),
            "start_date": start_dt.strftime("%Y-%m-%d"),
            "end_date": end_dt.strftime("%Y-%m-%d"),
            "period": period,
            "half_day": bool(result_half),
            "reason": _extract_reason(raw),
        }

    base_day = start_day or now.date()
    if not (days or times or period or duration_days):
        # 只说「帮我请个假」：不替用户假设日期，留给追问
        return {
            "leave_type": detect_leave_type(raw),
            "start": "", "end": "", "start_date": "", "end_date": "",
            "period": "", "half_day": False,
            "reason": _extract_reason(raw),
        }
    if half_day or (period and not duration_days):
        end_day = end_day or base_day
        if period == "下午":
            start_dt, end_dt = _at(base_day, AFTERNOON_START), _at(end_day, DAY_END)
        else:
            start_dt, end_dt = _at(base_day, DAY_START), _at(end_day, MORNING_END)
        return {
            "leave_type": detect_leave_type(raw),
            "start": _fmt(start_dt),
            "end": _fmt(end_dt),
            "start_date": start_dt.strftime("%Y-%m-%d"),
            "end_date": end_dt.strftime("%Y-%m-%d"),
            "period": "下午" if period == "下午" else "上午",
            "half_day": True,
            "reason": _extract_reason(raw),
        }

    span_days = max(1, duration_days or 1)
    end_day = end_day or (base_day + timedelta(days=span_days - 1))
    start_dt = _at(base_day, DAY_START)
    end_dt = _at(end_day, DAY_END)
    return {
        "leave_type": detect_leave_type(raw),
        "start": _fmt(start_dt),
        "end": _fmt(end_dt),
        "start_date": start_dt.strftime("%Y-%m-%d"),
        "end_date": end_dt.strftime("%Y-%m-%d"),
        "period": "",
        "half_day": False,
        "reason": _extract_reason(raw),
    }


# ==================== 补字段（入职日期 / 职务代理人） ====================

_HIRE_DATE_RE = re.compile(
    r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?")
_AGENT_RE = re.compile(
    r"(?:职务代理人|代理人|委托给?|交给|由)\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})")
# 单独回一个名字时，这些词肯定不是同事名字
_NOT_A_NAME = ("明天", "后天", "今天", "上午", "下午", "中午", "晚上", "早上",
               "确认", "取消", "谢谢", "好的", "可以", "不行", "算了", "半天",
               "全天", "请假", "休假", "事假", "病假", "年假", "调休")


def strip_supplement(text: str, hire_date: str = "", agent: str = "") -> str:
    """去掉句子里已经作为「入职日期 / 职务代理人」传入的片段。

    工具同时收到 hire_date/agent 参数和原话时，原话里的那个日期不能被
    再当成请假开始时间（「入职日期2020-03-01」曾把请假日期改到 2020 年）。
    """
    out = str(text or "")
    if hire_date:
        out = _HIRE_DATE_RE.sub(" ", out)
    if agent:
        out = out.replace(str(agent), " ")
    return out


def parse_leave_supplement(text: str, need_hire: bool = False,
                           need_agent: bool = False) -> dict:
    """解析「补入职日期/职务代理人」这类回复。

    只在草稿确实缺这两个字段时启用（need_* 由调用方按草稿判断），
    避免把「改成 3 月 1 日」误当成入职日期。返回 rest 供调用方判断
    这句话是不是只补了字段、没有别的实义内容。
    """
    raw = str(text or "").strip()
    out = {"hire_date": "", "agent": "", "rest": raw, "rest_text": raw}
    if not raw:
        return out
    spans: list[tuple[int, int]] = []
    m = _HIRE_DATE_RE.search(raw)
    if m and (need_hire or "入职" in raw):
        y, mo, d = (int(m.group(i)) for i in (1, 2, 3))
        day = _safe_date(y, mo, d)
        if day:
            out["hire_date"] = day.strftime("%Y-%m-%d")
            spans.append((m.start(), m.end()))

    m = _AGENT_RE.search(raw)
    if m:
        out["agent"] = m.group(1)
        spans.append((m.start(), m.end()))
    elif need_agent:
        # 「陈潘」这种单独回一个名字：只有在等代理人时才这么理解
        name = re.sub(r"[\s，,。.!！]+", "", raw)
        if (2 <= len(name) <= 4 and re.fullmatch(r"[\u4e00-\u9fa5]+", name)
                and name not in _NOT_A_NAME and not has_date(name)
                and not detect_leave_type(name)
                and not detect_confirm(name) and not detect_cancel(name)):
            out["agent"] = name
            spans = [(0, len(raw))]

    if spans:
        rest_text = _strip_spans(raw, spans).strip()
        out["rest_text"] = rest_text
        rest = rest_text
        rest = _DATE_RE.sub(" ", rest)
        rest = _TIME_RE.sub(" ", rest)
        for name in LEAVE_TYPES:
            rest = rest.replace(name, " ")
        for word in ("入职日期", "入职时间", "职务代理人", "代理人", "入职",
                     "确认提交", "确认", "帮我", "给我", "这是", "交给",
                     "请", "要", "想", "的", "是", "为", "叫"):
            rest = rest.replace(word, " ")
        rest = re.sub(r"[，,。.!！?？、；;：:~～\s]+", "", rest)
        out["rest"] = rest
    return out


# ==================== 请求判定 ====================

_LEAVE_CUE_RE = re.compile(
    r"(请假|休假|调休|补休|年假|病假|事假|婚假|丧假|产假|陪产假|育儿假|"
    r"工伤|探亲假|哺乳假|产检假|流产假|请.{0,2}假|休.{0,2}假)")
# 制度/查询类问题不能当成请假请求
_POLICY_RE = re.compile(
    r"(制度|规定|流程|政策|规则|余额|剩余|额度|还有几天|多少天|几天|多久|"
    r"谁|哪些人|查询|查一下|统计|怎么请|如何请|需要什么|材料|标准|凭证)")
# 已经发生/不是请求的说法
_NOT_REQUEST_RE = re.compile(
    r"(提醒我|设个提醒|定个提醒|闹钟|日程|"
    r"(?:已经|刚|刚才).{0,6}(?:请假|休假|提交|请过)|"
    r"(?:请假|休假|调休|事假|病假|年假|婚假|丧假|产假)(?:了|过))")
_REQUEST_RE = re.compile(
    r"(帮我|给我|我要|我想|想要|申请|提交|走个|走一下|请个|请一下|提个|报个|开个)")
_QUESTION_TAIL_RE = re.compile(r"[?？]\s*$|吗\s*$|呢\s*$")
_LEAVE_QUERY_RE = re.compile(
    r"(查看|查询|查一下|查查|查|看看|看|列出|我的|我发起的|记录|历史|进度|状态|审批单|单子|余额|剩余|还有几天)"
    r".{0,12}(请假|休假|调休|年假|病假|事假|假条|审批)"
    r"|(请假|休假|调休|年假|病假|事假).{0,12}(记录|历史|进度|状态|审批|单子|余额|剩余|几天)")


def is_leave_query(text: str) -> bool:
    """是否是“查看/查询请假记录”，不是发起请假。

    2026-12-08 修复：查询语义单独识别。
    原因：「查看我的请假」含请假二字，旧规则把它当发起请求，直接回请假模板。
    """
    raw = str(text or "").strip()
    return bool(raw and _LEAVE_QUERY_RE.search(raw))


def is_leave_request(text: str) -> bool:
    """窄口径：只有明确在为「自己」发起请假时才走快路径。"""
    t = str(text or "").strip()
    if not t or not _LEAVE_CUE_RE.search(t):
        return False
    if is_leave_query(t):
        return False
    if re.search(r"(谁|哪些人).{0,4}(请假|休假|调休)", t):
        return False
    if _NOT_REQUEST_RE.search(t):
        return False
    if _POLICY_RE.search(t) and not _REQUEST_RE.search(t):
        return False
    # 「我要请假流程」这类：有请求动词但没有任何日期，本质还是在问规则
    if _POLICY_RE.search(t) and not _DATE_TOKEN_RE.search(t):
        return False
    return not (_QUESTION_TAIL_RE.search(t) and not _REQUEST_RE.search(t))


_CONFIRM_RE = re.compile(
    r"^(?:确认提交请假|确认提交|确认请假|确认|确定|提交|可以|行|好的?|嗯+|ok|okay)$",
    re.I)
_CANCEL_RE = re.compile(r"(取消请假|取消|算了|不请了|先不请|不用了|不提交)")
_TEMPLATE_REQUEST_RE = re.compile(r"(请假|休假|调休).{0,8}(模板|格式|填写|怎么填)")
_PLACEHOLDER_RE = re.compile(r"^[（(\[【]?\s*(填写|请填|示例|必填|可改|不能|yyyy|__|—|-)+\s*[)）\]】]?$")

_FORM_FIELDS = {
    "leave_type": re.compile(r"^(?:类型|假期类型|请假类型)\s*[:：]\s*(.+)$"),
    "time": re.compile(r"^(?:时间|起止时间|请假时间)\s*[:：]\s*(.+)$"),
    "reason": re.compile(r"^(?:事由|请假事由|原因)\s*[:：]\s*(.+)$"),
    "agent": re.compile(r"^(?:职务代理人|代理人|委托给)\s*[:：]\s*(.+)$"),
    "hire_date": re.compile(r"^(?:入职日期|入职时间)\s*[:：]\s*(.+)$"),
}


def _clean_form_value(value: str) -> str:
    out = re.sub(r"\s*（[^）]*）\s*$", "", str(value or "").strip())
    out = out.strip(" -*_·")
    return "" if _PLACEHOLDER_RE.match(out) else out[:80]


def build_leave_template(defaults: dict | None = None, now: datetime | None = None) -> str:
    """生成一次填完的请假模板；默认值来自用户记住的入职日期/代理人。

    2026-12-08 修复：先给可复制模板，不再逐字段追问。
    原因：用户反馈“一说请假就问半天”，模板一次性收集可把多轮对话压成一轮。
    """
    d = dict(defaults or {})
    today = (now or datetime.now()).date()
    day = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    typ = _clean_form_value(d.get("leave_type") or "")
    reason = _clean_form_value(d.get("reason") or "")
    agent = _clean_form_value(d.get("agent") or "")
    hire = _clean_form_value(d.get("hire_date") or "")
    return (
        "请假模板（复制下面几行填写后直接发我）：\n"
        f"类型：{typ or '（填写：调休/事假/病假/年假）'}\n"
        f"时间：{day} 09:00 → {day} 18:30（可改）\n"
        f"事由：{reason or '（填写事由）'}\n"
        f"职务代理人：{agent or '（填写同事姓名，不能是你本人）'}\n"
        f"入职日期：{hire or '（填写 yyyy-MM-dd）'}\n\n"
        "注意：职务代理人请填同事，不能是申请人本人。\n"
        "填完直接发回来，我会一次生成方案；确认后再提交。"
    )


def parse_leave_form(text: str, now: datetime | None = None) -> dict | None:
    """解析用户按模板填写的结构化请假信息；不是模板则返回 None。"""
    lines = [re.sub(r"^\s*[-*·]\s*", "", x).strip()
             for x in str(text or "").splitlines() if x.strip()]
    found: dict[str, str] = {}
    for line in lines:
        for name, pat in _FORM_FIELDS.items():
            m = pat.match(line)
            if m:
                found[name] = _clean_form_value(m.group(1))
                break
    if len(found) < 3 or not (found.get("time") or found.get("leave_type")):
        return None
    parsed = parse_leave_request(found.get("time") or "", now)
    hire = found.get("hire_date") or ""
    hm = _HIRE_DATE_RE.search(hire)
    if hm:
        hire = "-".join([hm.group(1), hm.group(2).zfill(2), hm.group(3).zfill(2)])
    else:
        hire = ""
    return {
        "leave_type": normalize_leave_type(found.get("leave_type") or ""),
        "start": parsed.get("start") or "",
        "end": parsed.get("end") or "",
        "start_date": parsed.get("start_date") or "",
        "end_date": parsed.get("end_date") or "",
        "period": parsed.get("period") or "",
        "half_day": parsed.get("half_day") or False,
        "reason": found.get("reason") or "",
        "agent": found.get("agent") or "",
        "hire_date": hire,
        "is_form": True,
    }


def needs_leave_template(text: str, defaults: dict | None = None,
                         now: datetime | None = None) -> bool:
    """是否应该先发模板：用户没一次给全必填字段时就发，避免逐项追问。"""
    raw = str(text or "").strip()
    if not raw:
        return False
    if detect_confirm(raw) or detect_cancel(raw):
        return False
    if _TEMPLATE_REQUEST_RE.search(raw):
        return True
    if not is_leave_request(raw):
        return False
    form = parse_leave_form(raw, now)
    if form:
        return not (form.get("leave_type") and form.get("start")
                    and form.get("agent") and form.get("hire_date"))
    parsed = parse_leave_request(raw, now)
    sup = parse_leave_supplement(raw)
    d = dict(defaults or {})
    return not (parsed.get("leave_type") and parsed.get("start")
                and (sup.get("agent") or d.get("agent"))
                and (sup.get("hire_date") or d.get("hire_date")))


def detect_confirm(text: str) -> bool:
    t = re.sub(r"[\s，,。.!！~～]+", "", str(text or ""))
    return bool(_CONFIRM_RE.match(t))


def detect_cancel(text: str) -> bool:
    return bool(_CANCEL_RE.search(str(text or "")))


# ==================== 草稿（预览 ↔ 确认 复用） ====================

DRAFT_TTL = 900  # 15 分钟：和澄清挂起保持一致
from app.agent_core.turn_state import StateDict

# 跨轮状态唯一入口：sqlite + TTL + 锁；重启/多 worker 共享
_DRAFTS = StateDict("leave_draft")

_DRAFT_FIELDS = ("leave_type", "start", "end", "period", "half_day", "reason",
                 "agent", "hire_date", "images")


def draft_key(chat_id: str, sender_id: str = "", sender: str = "") -> str:
    who = str(sender_id or sender or "").strip()
    return f"{chat_id or ''}|{who}"


def load_draft(key: str) -> dict:
    item = _DRAFTS.get(key)
    if not item:
        return {}
    if time.time() > float(item.get("expires") or 0):
        _DRAFTS.pop(key, None)
        return {}
    return dict(item)


def save_draft(key: str, draft: dict) -> dict:
    now = time.time()
    for k, v in list(_DRAFTS.items()):
        if now > float(v.get("expires") or 0):
            _DRAFTS.pop(k, None)
    item = dict(draft)
    item["expires"] = now + DRAFT_TTL
    _DRAFTS[key] = item
    return item


def merge_draft(key: str, updates: dict) -> dict:
    """新信息覆盖旧值；空值不擦除已填内容（用户只回一句「病假」也不丢时间）。"""
    draft = load_draft(key)
    for name in _DRAFT_FIELDS:
        value = updates.get(name)
        if value in (None, "", []):
            continue
        draft[name] = value
    return save_draft(key, draft)


def drop_draft(key: str) -> None:
    _DRAFTS.pop(key, None)


# ==================== 用户默认值（入职日期 / 代理人） ====================

from app.agent_core.state_paths import state_path

# 状态文件唯一路径来源：测试进程自动落临时目录，避免读写生产根目录
_DEFAULTS_FILE = state_path("leave_defaults.json", "LEAVE_DEFAULTS_FILE")
_DEFAULTS: dict[str, dict] | None = None


def _defaults() -> dict[str, dict]:
    global _DEFAULTS
    if _DEFAULTS is None:
        try:
            with open(_DEFAULTS_FILE, encoding="utf-8") as fh:
                data = json.load(fh)
            _DEFAULTS = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _DEFAULTS = {}
    return _DEFAULTS


def user_default(key: str, name: str) -> str:
    if not key:
        return ""
    return str((_defaults().get(key) or {}).get(name) or "")


def remember_user_default(key: str, **values) -> None:
    """记住入职日期/代理人：这两个字段几乎不随每次请假变化，问一次就够了。"""
    if not key:
        return
    data = _defaults()
    item = dict(data.get(key) or {})
    for name, value in values.items():
        text = str(value or "").strip()
        if text and item.get(name) != text:
            item[name] = text[:40]
    if not item:
        return
    data[key] = item
    try:
        with open(_DEFAULTS_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"[LEAVE] 默认值写入失败: {e}")
