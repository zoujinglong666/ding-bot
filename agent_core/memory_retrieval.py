# -*- coding: utf-8 -*-
"""记忆检索的纯函数层（P0）：分词、BM25、RRF 融合、时间/近因排序。

所有打分规则集中在这里，`memory_store.recall` 只负责取数、编排路线与写访问计数；
不引入外部依赖，也不改变存储模型。FTS5 是可选加速路径，不可用时自动回退
到这里的 Python BM25。
"""
from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence

_TOKEN_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]+")
_CONFIDENCE_WEIGHT = {"grounded": 1.0, "asserted": 0.6, "unverified": 0.2}

# 时间排序里各信号的权重：与旧 recall 的打分口径保持同一量纲，
# 但只把“时间/近因”作为独立一路，不再与关键词重叠数硬拼成一个总分。
TEMPORAL_SALIENCE_WEIGHT = 0.5
TEMPORAL_CONFIDENCE_WEIGHT = 0.4
TEMPORAL_ACCESS_WEIGHT = 0.02
TEMPORAL_HALF_LIFE_DAYS = 30.0
STALE_PENALTY = 0.4


def tokenize(text: str) -> list[str]:
    """中文按 2-gram、英文数字按整词切分（与旧 `_bigrams` 同口径）。

    返回列表而不是集合，保留重复 token 以便 BM25 计算词频；
    长度 <= 2 的连续片段直接作为一个 token（如「天气」「AI」）。
    """
    tokens: list[str] = []
    for run in _TOKEN_RE.findall(str(text or "").lower()):
        if len(run) <= 2:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


def fts_trigrams(query: str) -> list[str]:
    """给 FTS5 trigram 索引用的查询三元组；不足 3 字返回空列表。"""
    grams: list[str] = []
    seen: set[str] = set()
    for run in _TOKEN_RE.findall(str(query or "").lower()):
        if len(run) < 3:
            continue
        for i in range(len(run) - 2):
            gram = run[i:i + 3]
            if gram not in seen:
                seen.add(gram)
                grams.append(gram)
    return grams[:64]


def confidence_weight(confidence: str) -> float:
    return _CONFIDENCE_WEIGHT.get(str(confidence or "").lower(), 0.4)


def recency_score(ts: float, half_life_days: float = TEMPORAL_HALF_LIFE_DAYS) -> float:
    """半衰期式近因：30 天前的记忆权重减半，避免旧记忆长期霸榜。"""
    try:
        age_days = max(0.0, (time.time() - float(ts or 0)) / 86400.0)
    except (TypeError, ValueError):
        return 0.0
    return 0.5 ** (age_days / max(1.0, half_life_days))


def bm25_scores(query: str, docs: Mapping[str, str],
                k1: float = 1.5, b: float = 0.75) -> dict[str, float]:
    """对 `docs: id -> 文本` 计算 BM25 分数；不命中的文档不返回。"""
    q_tokens = tokenize(query)
    if not q_tokens or not docs:
        return {}
    doc_tokens: dict[str, list[str]] = {}
    doc_tf: dict[str, dict[str, int]] = {}
    df: dict[str, int] = {}
    total_len = 0
    for doc_id, text in docs.items():
        toks = tokenize(text)
        doc_tokens[doc_id] = toks
        total_len += len(toks)
        tf: dict[str, int] = {}
        for tok in toks:
            tf[tok] = tf.get(tok, 0) + 1
        doc_tf[doc_id] = tf
        for tok in tf:
            df[tok] = df.get(tok, 0) + 1
    n_docs = len(doc_tokens)
    avgdl = (total_len / n_docs) if n_docs else 1.0
    if avgdl <= 0:
        avgdl = 1.0
    unique_query = list(dict.fromkeys(q_tokens))
    scores: dict[str, float] = {}
    for doc_id, tf in doc_tf.items():
        dl = len(doc_tokens[doc_id])
        score = 0.0
        for tok in unique_query:
            freq = tf.get(tok, 0)
            if not freq:
                continue
            df_tok = df.get(tok, 0)
            idf = math.log(1.0 + (n_docs - df_tok + 0.5) / (df_tok + 0.5))
            denom = freq + k1 * (1.0 - b + b * dl / avgdl)
            score += idf * (freq * (k1 + 1.0) / denom)
        if score > 0:
            scores[doc_id] = score
    return scores


def bm25_rank(query: str, docs: Mapping[str, str],
              k1: float = 1.5, b: float = 0.75) -> list[str]:
    """返回按 BM25 降序排列的文档 id（同分保持输入顺序）。"""
    scores = bm25_scores(query, docs, k1=k1, b=b)
    order = {doc_id: idx for idx, doc_id in enumerate(docs)}
    return sorted(scores, key=lambda d: (-scores[d], order.get(d, 0)))


def rrf_fuse(rankings: Mapping[str, Sequence[str]],
             weights: Mapping[str, float] | None = None,
             k: int = 60) -> dict[str, float]:
    """Reciprocal Rank Fusion：多路名次融合，避免不同量纲的分数硬拼。"""
    fused: dict[str, float] = {}
    weights = weights or {}
    # rank 从 1 开始是 RRF 的常见约定；k 越大越平滑。
    for route, ranked in (rankings or {}).items():
        weight = float(weights.get(route, 1.0))
        for idx, item in enumerate(ranked or []):
            key = str(item)
            fused[key] = fused.get(key, 0.0) + weight / (k + idx + 1)
    return fused


def temporal_rank(items: Sequence[Mapping[str, object]],
                  now: float | None = None,
                  half_life_days: float = TEMPORAL_HALF_LIFE_DAYS) -> list[str]:
    """按近因 + 显著性 + 置信度 + 访问次数排序；stale 降权但不隐藏。"""
    current = time.time() if now is None else float(now)
    scored: list[tuple[float, int, str]] = []
    for idx, item in enumerate(items):
        try:
            ts = float(item.get("updated_at_ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts > 0:
            age_days = max(0.0, (current - ts) / 86400.0)
            recency = 0.5 ** (age_days / max(1.0, half_life_days))
        else:
            recency = 0.0
        try:
            salience = float(item.get("salience") or 0.5)
        except (TypeError, ValueError):
            salience = 0.5
        try:
            access = min(int(float(item.get("access_count") or 0)), 10)
        except (TypeError, ValueError):
            access = 0
        score = (
            recency * 0.5
            + salience * TEMPORAL_SALIENCE_WEIGHT
            + confidence_weight(str(item.get("confidence") or "")) * TEMPORAL_CONFIDENCE_WEIGHT
            + access * TEMPORAL_ACCESS_WEIGHT
        )
        if item.get("dream_state") == "stale":
            score *= STALE_PENALTY
        scored.append((score, idx, str(item.get("id") or "")))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item_id for _, _, item_id in scored]
