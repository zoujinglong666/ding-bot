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


# ── 「字段名: 值」断言行解析（唯一实现）────────────────────────────────────
# 原来 memory_guard 与 tool_evidence 各写一份同名 _CLAIM_RE，字段集和取值范围略有
# 不同（一个允许无冒号、限 24 字且遇 ，。；、 截断；一个必须有冒号、取到行尾）。
# 2026-12-23 收敛到这一个实现，两个调用方各自传参数，行为保持不变。
DEFAULT_CLAIM_FIELDS = "姓名|职位|部门|角色|直属主管|工号|组织"
#: 长期记忆门禁的字段集：比默认多一个「负责人」（沿用旧口径，不做增删）。
MEMORY_CLAIM_FIELDS = DEFAULT_CLAIM_FIELDS + "|负责人"
#: 取值遇到这些字符就截断（记忆门禁口径）。
CLAIM_VALUE_STOP = "，。；、"


def iter_claims(text: str, *, fields: str = DEFAULT_CLAIM_FIELDS,
                require_colon: bool = True, value_min: int = 1,
                value_max: int = 0, value_stop: str = "") -> list[tuple[str, str]]:
    """从「字段名: 值」这类文本里抽出断言，返回 [(字段名, 取值)]。

    - `fields`：字段名的正则片段（词表见 app.agent_core.common.words）。
    - `require_colon`：字段名后必须带冒号（tool_evidence 的口径）；
      False 时冒号可有可无（memory_guard 的口径）。
    - `value_min` / `value_max`：取值长度上下限（0 表示不限）。
    - `value_stop`：取值遇到这些字符就截断。
    """
    value = r"[^\n" + re.escape(value_stop) + r"]" if value_stop else r"[^\n]"
    quant = "{%d,}" % value_min if not value_max else "{%d,%d}" % (value_min, value_max)
    colon = r"[:：]" if require_colon else r"[:：]?"
    pattern = re.compile(rf"(?P<key>{fields})\s*{colon}\s*(?P<value>{value}{quant})")
    return [(m.group("key"), m.group("value").strip())
            for m in pattern.finditer(str(text or ""))]

