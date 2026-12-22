# -*- coding: utf-8 -*-
"""纯文本公共函数：不解释用户意图，只做无副作用的格式处理。

引用上下文（被引用的原文）在这里有唯一定义：
`strip_quoted` 剥引用块、`ask_text` 取本轮真实诉求的最后一行。
放在这里是因为门禁层（app.agent_core.fast_path_guards）也要用同一口径，
而本模块不依赖任何其它模块，不会引入循环依赖。
"""
from __future__ import annotations

import hashlib
import re

# 入站层把被引用的原文前置成一行：[引用@某人] 原文 / 【引用】原文。
# 它只是理解「这条/上面那条」的上下文，不是本轮诉求本身——命令匹配、子问题切分、
# 剩余子句提取都必须先剥掉，否则引用别人的一条多诉求长消息会被拆成本轮的子问题。
QUOTED_BLOCK_RE = re.compile(r"^\s*[\[【]引用[^\]】\n]*[\]】][^\n]*\n?")


def strip_quoted(question: str) -> str:
    """去掉引用块，返回本轮真实诉求（引用上下文处理的唯一口径）。"""
    return QUOTED_BLOCK_RE.sub("", str(question or ""), count=1).strip()


def ask_text(question: str) -> str:
    """取本轮真实诉求的最后一行（引用上下文已由 strip_quoted 剥掉）。"""
    ask = strip_quoted(question)
    lines = [x.strip() for x in ask.splitlines() if x.strip()]
    return lines[-1] if lines else ask


def clean_sender(raw: str) -> str:
    """发送人昵称是不可信输入：去换行、压缩空白、截断。"""
    return re.sub(r"[\r\n]+", " ", str(raw or "")).strip()[:40] or "群友"


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def short_id(value: str, size: int = 8) -> str:
    return str(value or "")[-size:]


def sha256_prefix(text: str, size: int = 12) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:size]
