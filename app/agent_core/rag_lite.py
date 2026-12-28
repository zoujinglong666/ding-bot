# -*- coding: utf-8 -*-
"""RAG-lite 排序层：关键词 + 2-gram 融合召回 + LLM 重排。

设计约束（与 PROJECT_GUIDE.md 的隐私与检索口径一致）：
- 不落库、不引入向量库：消息由调用方实时拉取，只在本次调用内存中排序。
- 不解释用户原文：query / tokens 由上游 ContentSemantics 或工具参数给出。
- LLM 重排失败、超时、未配置模型时自动降级为字面分数排序，能力永远可用。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, replace
from collections.abc import Awaitable, Callable, Iterable

# 融合权重：实体词命中、2-gram 重叠、时间近因（越新越高）
W_KEYWORD = 0.45
W_BIGRAM = 0.40
W_RECENCY = 0.15
# LLM 重排只处理字面召回的前 N 条，控制 token 与延迟。
# 2026-12-28 实测：3 秒超时下重排几乎 100% 被取消（白花 3 秒后回退字面排序）；
# 缩到 15 条 + 5 秒预算，主模型用快速 SenseNova 时可在预算内完成。
LLM_TOP_N = max(4, int(os.getenv("RAG_RERANK_TOP_N", "15") or 15))
LLM_TIMEOUT = max(1.0, float(os.getenv("RAG_RERANK_TIMEOUT", "5.0") or 5.0))
# 重排后送进上下文的最大条数（原文保真，不做总结）
@dataclass(frozen=True)
class RankedMessage:
    """一条带排序分数的群消息（纯内存结构，不落盘）。"""
    mid: str
    ts: str
    sender: str
    text: str
    link: str = ""
    score: float = 0.0
    reason: str = ""


def bigrams(text: str) -> set[str]:
    """中文 2-gram：无需分词/向量，覆盖中英文数字混合。"""
    grams: set[str] = set()
    for token in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]+", str(text or "").lower()):
        if len(token) <= 2:
            grams.add(token)
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


def lexical_score(tokens: Iterable[str], query: str,
                  text: str, sender: str) -> tuple[float, float]:
    """返回 (关键词命中率, 2-gram 重叠率)，取值均为 0-1。"""
    token_list = [str(t).lower() for t in tokens if str(t or "").strip()]
    hay = f"{sender} {text}".lower()
    hit = (sum(1 for t in token_list if t in hay) / len(token_list)) if token_list else 0.0
    q_grams = bigrams(query)
    d_grams = bigrams(f"{sender} {text}")
    overlap = (len(q_grams & d_grams) / len(q_grams)) if q_grams else 0.0
    return round(hit, 4), round(overlap, 4)


def fuse_score(hit: float, overlap: float, recency: float) -> float:
    """融合字面分数；recency 为 0-1，越新越高。"""
    return round(W_KEYWORD * hit + W_BIGRAM * overlap + W_RECENCY * recency, 4)


def score_messages(
    query: str,
    tokens: Iterable[str],
    rows: list[tuple[str, str, str, str, str]],
) -> list[RankedMessage]:
    """对 (mid, ts, sender, text, link) 列表打分，按分数降序返回。

    调用方保证 rows 已按时间升序，recency 用下标占比表示新旧。
    """
    if not rows:
        return []
    total = float(len(rows))
    scored: list[RankedMessage] = []
    for idx, (mid, ts, sender, text, link) in enumerate(rows):
        hit, overlap = lexical_score(tokens, query, text, sender)
        recency = idx / total
        scored.append(RankedMessage(
            mid=mid, ts=ts, sender=sender, text=text, link=link,
            score=fuse_score(hit, overlap, recency),
        ))
    scored.sort(key=lambda x: (-x.score, x.ts))
    return scored


def _parse_ranking(content: str, size: int) -> list[tuple[int, float, str]]:
    """从 LLM 输出抽取 ranking，容错 ```json 代码块与尾随文字。"""
    if not content:
        return []
    match = re.search(r"\{.*\}", content, re.S)
    raw = match.group(0) if match else content
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    ranking = obj.get("ranking") if isinstance(obj, dict) else None
    if not isinstance(ranking, list):
        return []
    out: list[tuple[int, float, str]] = []
    for item in ranking:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("id"))
            score = float(item.get("score"))
        except (TypeError, ValueError):
            continue
        reason = str(item.get("reason") or "")[:20]
        if 1 <= idx <= size and 0.0 <= score <= 1.0:
            out.append((idx, score, reason))
    return out


LlmFn = Callable[[str, str], Awaitable[str]]


async def llm_rerank(
    query: str,
    items: list[RankedMessage],
    llm_fn: LlmFn | None,
    timeout: float = LLM_TIMEOUT,
) -> list[RankedMessage]:
    """LLM 重排：给候选重新打分；无模型/失败/超时均降级为原排序。"""
    if not items or llm_fn is None:
        return items
    lines = "\n".join(
        f"{i}. [{m.ts}] {m.sender}: {m.text[:120]}"
        for i, m in enumerate(items, 1))
    system = (
        "你是群消息检索重排器。根据用户问题给每条候选消息打相关性分（0-1），"
        "与问题无关的消息给0分。只输出 JSON："
        '{"ranking":[{"id":序号,"score":0到1,"reason":"不超过10字"}]}，不要输出其他文字。'
    )
    user = f"问题：{query[:300]}\n候选消息：\n{lines}"
    try:
        content = await asyncio.wait_for(llm_fn(system, user), timeout=timeout)
    except (TimeoutError, Exception):
        return items
    ranking = _parse_ranking(content, len(items))
    if not ranking:
        return items
    by_idx = {idx: (score, reason) for idx, score, reason in ranking}
    out = [
        replace(items[i - 1], score=by_idx.get(i, (items[i - 1].score, items[i - 1].reason))[0],
                reason=by_idx.get(i, (items[i - 1].score, items[i - 1].reason))[1])
        for i in range(1, len(items) + 1)
    ]
    out.sort(key=lambda x: (-x.score, x.ts))
    return out
