# -*- coding: utf-8 -*-
"""纯文本公共函数：不解释用户意图，只做无副作用的格式处理。"""
from __future__ import annotations

import hashlib
import re


def clean_sender(raw: str) -> str:
    """发送人昵称是不可信输入：去换行、压缩空白、截断。"""
    return re.sub(r"[\r\n]+", " ", str(raw or "")).strip()[:40] or "群友"


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def short_id(value: str, size: int = 8) -> str:
    return str(value or "")[-size:]


def sha256_prefix(text: str, size: int = 12) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:size]
