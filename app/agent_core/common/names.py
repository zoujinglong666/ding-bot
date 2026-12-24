# -*- coding: utf-8 -*-
"""中文姓名通用口径（纯文本工具，不绑定具体问题或专用工具）。

- chinese_name：从「CharlesPan(陈潘)」「Alex（林厚镇）」中取中文姓名；
- chinese_surname：中文姓名的首字；
- surname_initial：中文姓氏的拼音首字母（A–Z），英文名一律不参与；
- display_contact_name：通讯录展示名优先中文姓名，英文名作补充。

姓名/姓氏类语义由模型理解，这里只提供确定性文本口径，供通用工具复用。
"""
from __future__ import annotations

import re

_CJK_RUN = re.compile(r"[\u4e00-\u9fa5]+")
_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")

try:
    from pypinyin import Style, lazy_pinyin
except ImportError:  # 可选依赖：缺库时返回空串，由调用方按证据如实说明
    lazy_pinyin = None
    Style = None


def chinese_name(text: str) -> str:
    """取首个连续中文片段（中文姓名）；无中文返回空串。"""
    m = _CJK_RUN.search(str(text or ""))
    return m.group(0) if m else ""


def chinese_surname(text: str) -> str:
    """中文姓氏 = 中文姓名首字。"""
    return chinese_name(text)[:1]


def surname_initial(text: str) -> str:
    """中文姓氏拼音首字母（A–Z）；无中文姓名返回空串。"""
    surname = chinese_surname(text)
    if not surname or lazy_pinyin is None:
        return ""
    first = lazy_pinyin(surname, style=Style.FIRST_LETTER)
    letter = str(first[0] if first else "").strip().upper()
    return letter if len(letter) == 1 and "A" <= letter <= "Z" else ""


def display_contact_name(person: dict) -> str:
    """通讯录展示名：中文姓名优先，英文名作为括号补充。"""
    data = person if isinstance(person, dict) else {}
    nick = str(data.get("nick") or "").strip()
    name = str(data.get("name") or "").strip()
    cn = chinese_name(nick) or chinese_name(name)
    if not cn:
        return nick or name
    for raw in (nick, name):
        for token in _LATIN_TOKEN.findall(raw):
            if token.lower() != cn.lower():
                return f"{cn}（{token}）"
    return cn
