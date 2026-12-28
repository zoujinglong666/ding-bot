# -*- coding: utf-8 -*-
"""汉字笔画数只读查询（供受限计算沙箱通用调用，不依赖模型心算）。

数据来源：Make Me a Hanzi（graphics.txt，简化字标准笔顺）为主，
Unihan kTotalStrokes 作为生僻字兜底；只保留「汉字 -> 笔画数」映射，
不包含任何外部文件/网络访问能力。数据文件为 zlib 压缩 JSON，随仓库分发。
"""
from __future__ import annotations

import json
import threading
import zlib
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parent / "data" / "chinese_strokes.json.zlib"
_MAP: dict[str, int] | None = None
_LOCK = threading.Lock()


def _load() -> dict[str, int]:
    global _MAP
    if _MAP is not None:
        return _MAP
    with _LOCK:
        if _MAP is not None:
            return _MAP
        try:
            raw = zlib.decompress(_DATA_PATH.read_bytes()).decode("utf-8")
            obj = json.loads(raw)
            _MAP = {str(k): int(v) for k, v in obj.items()} if isinstance(obj, dict) else {}
        except (OSError, ValueError, zlib.error):
            _MAP = {}
    return _MAP


def stroke_count(ch: str) -> int | None:
    """单个字符的笔画数；非汉字或未收录返回 None。"""
    text = str(ch or "")
    if len(text) != 1:
        return None
    return _load().get(text)


def chinese_strokes(text: Any) -> list[int | None]:
    """返回文本每个字符的笔画数列表；非汉字/未收录为 None。

    例如 chinese_strokes("陈福") -> [7, 13]。
    """
    return [stroke_count(ch) for ch in str(text or "")]
