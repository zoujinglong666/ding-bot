# -*- coding: utf-8 -*-
"""示例相似度路由层（阶段 B + embedding 升级）。

分层决策（实测数据支撑，见 evals/ 与 tests/run_verified.py）：
1. 字符 n-gram 相似度先行：命中即放行，零模型开销。
2. n-gram 未命中时用 embedding 相似度补充（fastembed + bge-small-zh-v1.5）。
   实测在「n-gram 覆盖不到的改写句」上召回从 3/16 提升到 16/16。
3. 三道安全门禁（非语义猜测，命中即弃权）：
   - 组织范围冲突：问全集团却只能按本群统计 → 会答错
   - 部门范围冲突：问某部门人数却按全集团口径回答 → 会答错
   - 否定+极值歧义：「谁没发言最多」同时像两个意图
4. 负例门禁：正例相似度减去「该意图的对抗负例」相似度必须留出间隔，
   否则说明这句话更像负例，不放行。

为什么不用纯 embedding 替换 n-gram：
    实测纯 embedding 在黄金集上有 5 条错误放行（组织范围冲突 4 条 +「群主是谁」），
    而 n-gram + 门禁的错误放行为 0。embedding 只作为「补充召回」，
    决策仍必须通过同一套门禁，因此错误放行保持为 0。

为什么不用对比式打分（pos - neg 直接作为分数）：
    实测错误放行飙到 14~18 条，且正确数下降，已放弃。

相似度直接作为置信度来源（模型自报置信度不可靠）。
"""
from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict

from app.agent_core import embeddings
from app.agent_core.intent_exemplars import INTENT_EXEMPLARS
from app.agent_core.intent_layer import (
    has_external_scope, has_named_dept_scope, question_explicit_scope,
)
from app.agent_core.semantic_labels import classify as classify_semantic

_TOKEN_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]+")

# 原有 6 个只读统计类意图：实测 precision=1.0，阈值 0.5/0.06。
_BASE_ROUTE_INTENTS = frozenset({
    "speaker_stats", "unspoken", "group_members", "whole_org", "redpacket", "code_qa",
})
# 扩展白名单：规则层实测 precision≈1.0 的人簇意图。槽位由 dispatch_intent
# 从问题原文解析，不依赖向量命中时填入。用更高阈值 + 对抗负例门控误放行。
EXPANDED_ROUTE_INTENTS = frozenset({
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
})
SAFE_ROUTE_INTENTS = _BASE_ROUTE_INTENTS | EXPANDED_ROUTE_INTENTS
EXPANDED_ACCEPT = float(os.getenv("ROUTE_EXPANDED_ACCEPT", "0.72"))
EXPANDED_EMBED_ACCEPT = float(os.getenv("ROUTE_EXPANDED_EMBED_ACCEPT", "0.78"))
EXPANDED_MARGIN = float(os.getenv("ROUTE_EXPANDED_MARGIN", "0.08"))


def _threshold(intent: str, base: float, expanded: float) -> float:
    return max(base, expanded) if intent in EXPANDED_ROUTE_INTENTS else base

ROUTE_EXAMPLES: dict[str, tuple[str, ...]] = {
    "speaker_stats": (
        "今天谁发言最多", "谁说话最多", "发言量排名", "每个人发言几条",
        "今天发言统计", "谁最活跃", "统计一下大家的发言数", "谁发的消息最多",
    ),
    "unspoken": (
        "今天谁没发言", "谁没说话", "谁在潜水", "谁没冒泡",
        "有谁没发言", "哪些人一直没说话", "今天谁没冒泡",
    ),
    "group_members": (
        "群里几个人", "本群多少人", "群里有谁", "这个群多少人",
        "群成员有哪些", "当前群一共多少人", "这个群里都有谁",
    ),
    "whole_org": (
        "全集团多少人", "全公司有多少人", "全员名单", "公司一共多少人",
        "整个集团有多少人", "全公司人数", "把公司所有人都列出来",
        "列出全公司所有人", "公司所有人名单",
    ),
    "redpacket": (
        "谁发了红包", "红包记录", "今天谁发红包", "红包统计",
        "群里谁发过红包", "红包名单",
    ),
    "code_qa": (
        "PlusTable 怎么用", "PlusTable 分页参数怎么配", "v-hasPermi 用法",
        "DataSelect 怎么配置", "公共组件有哪些", "PlusPage 怎么用",
    ),
}
# 所有可路由意图的例句都从 intent_exemplars 派生（单一数据源）：
# 此前 base 意图在 ROUTE_EXAMPLES 另存一份，新增写法时只补一边就会漂移。
for _routed in sorted(SAFE_ROUTE_INTENTS | {"action"}):
    if _routed in INTENT_EXEMPLARS:
        ROUTE_EXAMPLES[_routed] = tuple(INTENT_EXEMPLARS[_routed][:12])

# 对抗负例：与正例语义相近但「绝不能放行」的句子。
# 用于负例门禁：若问题与某意图负例的相似度逼近正例相似度，说明它更像负例。
ROUTE_NEGATIVES: dict[str, tuple[str, ...]] = {
    "speaker_stats": ("今天谁没发言", "谁在潜水", "全集团谁发言最多",
                      "全公司谁发言最多"),
    "unspoken": ("今天谁发言最多", "谁说话最多"),
    "group_members": ("全集团多少人", "群主是谁", "全公司有多少人"),
    "whole_org": ("群里几个人", "本群多少人"),
    "redpacket": ("今天谁发言最多",),
    "code_qa": ("今天谁发言最多", "test构建"),
    # 人簇之间高度相似，负例比正例更重要：宁可弃权交给 LLM，也不要错放行。
    "person_profile": ("高管有哪些", "行政主管是谁", "我的主管是谁",
                       "研发中心有哪些人", "群主是谁"),
    "role_members": ("张三是什么职位", "高管有哪些", "研发中心有哪些人", "我的部门是什么"),
    "dept_members": ("全集团多少人", "行政主管是谁", "张三在哪个部门"),
    "executives": ("张三是不是高管", "研发中心有哪些人", "行政主管是谁",
                   "把公司所有人都列出来"),
    "leader": ("张三是什么职位", "王五是不是我的上级", "行政主管是谁"),
    "relationship": ("我的主管是谁", "张三的部门是什么", "高管有哪些"),
    "self_attribute": ("张三的部门是什么", "我的主管是谁", "王五是不是我的上级"),
    "contact_info": ("张三的部门是什么", "高管有哪些", "我的主管是谁"),
}

ACCEPT_THRESHOLD = float(os.getenv("ROUTE_ACCEPT_THRESHOLD", "0.5"))
MARGIN_THRESHOLD = float(os.getenv("ROUTE_MARGIN_THRESHOLD", "0.06"))

# embedding 层阈值：实测在 64 条黄金集 + 21 条改写集上扫描得出，
# 该组参数下错误放行为 0 且改写集召回 16/16。
EMBED_ACCEPT_THRESHOLD = float(os.getenv("ROUTE_EMBED_ACCEPT", "0.62"))
EMBED_MARGIN_THRESHOLD = float(os.getenv("ROUTE_EMBED_MARGIN", "0.01"))
EMBED_NEG_GAP = float(os.getenv("ROUTE_EMBED_NEG_GAP", "0.01"))

# 门禁弃权与「分数够但被拦下」是两类信号：前者说明向量层主动认为不安全，
# 后者才可用于跨层一致性校准。调用方不再手写一串 reason 排除名单。
GATE_REASONS = frozenset({
    "empty", "no_examples", "not_whitelisted", "scope_conflict",
    "dept_conflict", "sensitive_role", "ambiguous", "unresolved_reference",
    "external_scope_conflict",
    # top1/top2 咬得太近 = 向量自己都不确定；与准入层 margin<0.06 门禁同语义，
    # 这种弃权不能反过来校准模型置信度（否则用不确定的向量压低正确判断）。
    "margin_too_small",
})


def agreement_eligible(vr: dict | None) -> bool:
    """这条向量弃权是否有资格参与模型一致性校准。

    低分弃权（生产日志里 score=0.32~0.55）只是「没认出来」，拿它的 top 意图
    去压低正确模型结论会把置信度误压到 0.6；门禁弃权同理。
    """
    if not vr:
        return False
    if vr.get("accepted"):
        return True
    if str(vr.get("reason") or "") in GATE_REASONS:
        return False
    floor = ACCEPT_THRESHOLD if vr.get("backend") == "ngram" else EMBED_ACCEPT_THRESHOLD
    try:
        return float(vr.get("score") or 0.0) >= floor
    except (TypeError, ValueError):
        return False

# ---- 安全门禁（不是语义猜测）----
# 相似度分不清「群里谁发言最多」和「全集团谁发言最多」，但后者若被放行，
# 工具只会按本群统计，会给出错误答案——这类错误必须由门禁拦掉。
# 范围口径唯一来源：app.agent_core.intent_layer.question_explicit_scope。
_GROUP_SCOPED_INTENTS = frozenset({
    "speaker_stats", "unspoken", "group_members", "redpacket",
})
# 极性相反的意图：向量 top1/top2 咬得很近时，谁都不该直接放行。
_POLARITY_PAIRS = (frozenset({"speaker_stats", "unspoken"}),)

_VEC_LOCK = threading.Lock()
_EX_VECS: dict[str, list[tuple[str, tuple[float, ...]]]] | None = None
_NEG_VECS: dict[str, list[tuple[str, tuple[float, ...]]]] | None = None


_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")
_WHITESPACE_RE = re.compile(r"[\s\u3000]+")


def normalize_question(question: str) -> str:
    """门禁判定前归一化：去零宽/控制字符、去空白、全角转半角。

    门禁是安全边界，不能被「全 集 团」「全集团」这类写法绕过。
    """
    q = _ZERO_WIDTH_RE.sub("", str(question or ""))
    q = _WHITESPACE_RE.sub("", q)
    # 全角字母数字与常用标点转半角
    out = []
    for ch in q:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def has_org_scope(question: str) -> bool:
    return question_explicit_scope(question) == "org"


def guard_reason(question: str, intent: str) -> str:
    """返回命中的门禁名；未命中返回空串。"""
    q = normalize_question(question)
    explicit = question_explicit_scope(q)
    if intent in _GROUP_SCOPED_INTENTS and explicit == "org":
        return "scope_conflict"
    if intent == "whole_org" and (explicit == "dept" or has_named_dept_scope(q)):
        return "dept_conflict"
    if intent == "whole_org" and classify_semantic(
            q, "sensitive_role_scope", min_score=0.6,
            default="no").label == "yes":
        return "sensitive_role"
    if intent in EXPANDED_ROUTE_INTENTS and classify_semantic(
            q, "unresolved_reference", min_score=0.6,
            default="no").label == "yes":
        return "unresolved_reference"
    # 开放话题（新闻/天气/股价等）必须留给意图模型裁决并调用 search_web；
    # 内部统计例句里的「今天」等高频词不能把这类问题抢进确定性路径。
    if intent in SAFE_ROUTE_INTENTS and has_external_scope(q):
        return "external_scope_conflict"
    return ""


def _grams(text: str) -> tuple[set[str], set[str]]:
    """返回 (1-gram, 2-gram) 集合；中文无空格，用字符 n-gram 近似语义。"""
    uni: set[str] = set()
    bi: set[str] = set()
    for token in _TOKEN_RE.findall((text or "").lower()):
        for ch in token:
            uni.add(ch)
        for i in range(len(token) - 1):
            bi.add(token[i:i + 2])
    return uni, bi


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _polarity_ambiguous(intent: str, second: str, margin: float,
                        limit: float = 0.03) -> bool:
    """两个极性相反的意图分数咬得太近：不猜，交回模型。"""
    pair = frozenset({str(intent or ""), str(second or "")})
    return margin < limit and pair in _POLARITY_PAIRS


def similarity(a: str, b: str) -> float:
    """0~1 相似度：2-gram 为主（更贴近语义），1-gram 兜底短句。"""
    ua, ba = _grams(a)
    ub, bb = _grams(b)
    return 0.7 * _jaccard(ba, bb) + 0.3 * _jaccard(ua, ub)


def _ngram_route(q: str, accept: float, margin_min: float) -> dict:
    scored: list[tuple[str, float, str]] = []
    for intent, examples in ROUTE_EXAMPLES.items():
        best, best_ex = 0.0, ""
        for ex in examples:
            s = similarity(q, ex)
            if s > best:
                best, best_ex = s, ex
        if best > 0:
            scored.append((intent, best, best_ex))
    if not scored:
        return {"intent": None, "score": 0.0, "margin": 0.0, "accepted": False,
                "candidates": [], "matched_example": "", "reason": "no_examples"}
    scored.sort(key=lambda x: -x[1])
    top_intent, top_score, top_ex = scored[0]
    second_intent = scored[1][0] if len(scored) > 1 else ""
    second = scored[1][1] if len(scored) > 1 else 0.0
    margin = top_score - second
    accept_i = _threshold(top_intent, accept, EXPANDED_ACCEPT)
    margin_i = _threshold(top_intent, margin_min, EXPANDED_MARGIN)
    candidates = [{"intent": i, "score": round(s, 4)} for i, s, _ in scored[:3]]
    accepted = (top_intent in SAFE_ROUTE_INTENTS and top_score >= accept_i
                and margin >= margin_i)
    guard = guard_reason(q, top_intent)
    if not accepted:
        reason = ("not_whitelisted" if top_intent not in SAFE_ROUTE_INTENTS
                  else "below_threshold" if top_score < accept_i else "margin_too_small")
    elif guard:
        accepted = False
        reason = guard
    elif _polarity_ambiguous(top_intent, second_intent, margin, 0.08):
        accepted = False
        reason = "ambiguous"
    else:
        reason = "accepted"
    return {"intent": top_intent, "score": round(top_score, 4),
            "margin": round(margin, 4), "accepted": accepted,
            "candidates": candidates, "matched_example": top_ex, "reason": reason}


def _example_vectors():
    """惰性计算并缓存示例向量；embedding 不可用时返回 (None, None)。"""
    global _EX_VECS, _NEG_VECS
    with _VEC_LOCK:
        if not embeddings.available():
            return None, None
        if _EX_VECS is not None and _NEG_VECS is not None:
            return _EX_VECS, _NEG_VECS
        ex: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
        for intent, examples in ROUTE_EXAMPLES.items():
            vecs = embeddings.embed(list(examples))
            if vecs is None:
                return None, None
            ex[intent] = list(zip(examples, vecs, strict=False))
        neg: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
        for intent, examples in ROUTE_NEGATIVES.items():
            vecs = embeddings.embed(list(examples))
            if vecs is None:
                return None, None
            neg[intent] = list(zip(examples, vecs, strict=False))
        _EX_VECS, _NEG_VECS = ex, neg
        return _EX_VECS, _NEG_VECS


def _embed_route(q: str) -> dict | None:
    """embedding 层判定；不可用时返回 None（由调用方回退 n-gram 结果）。"""
    ex_vecs, neg_vecs = _example_vectors()
    if not ex_vecs:
        return None
    qv = embeddings.embed([q])
    if not qv:
        return None
    query = qv[0]

    pos: dict[str, float] = {}
    matched: dict[str, str] = {}
    for intent, pairs in ex_vecs.items():
        best, best_ex = 0.0, ""
        for text, vec in pairs:
            s = embeddings.cosine(query, vec)
            if s > best:
                best, best_ex = s, text
        pos[intent] = best
        matched[intent] = best_ex
    if not pos:
        return None

    top = max(pos, key=pos.get)
    accept_i = _threshold(top, EMBED_ACCEPT_THRESHOLD, EXPANDED_EMBED_ACCEPT)
    margin_i = _threshold(top, EMBED_MARGIN_THRESHOLD, EXPANDED_MARGIN)
    order = sorted(pos.values(), reverse=True)
    top_score = order[0]
    second = order[1] if len(order) > 1 else 0.0
    margin = top_score - second
    neg_best = max((embeddings.cosine(query, vec)
                    for _, vec in (neg_vecs or {}).get(top, [])), default=0.0)
    neg_gap = top_score - neg_best
    candidates = [{"intent": i, "score": round(s, 4)}
                  for i, s in sorted(pos.items(), key=lambda kv: -kv[1])[:3]]

    result = {"intent": top, "score": round(top_score, 4),
              "margin": round(margin, 4), "neg_margin": round(neg_gap, 4),
              "candidates": candidates, "matched_example": matched.get(top, ""),
              "backend": embeddings.backend_name()}
    guard = guard_reason(q, top)
    if guard:
        return {**result, "accepted": False, "reason": guard}
    second_intent = candidates[1]["intent"] if len(candidates) > 1 else ""
    if _polarity_ambiguous(top, second_intent, margin, 0.03):
        return {**result, "accepted": False, "reason": "ambiguous"}
    if top not in SAFE_ROUTE_INTENTS:
        return {**result, "accepted": False, "reason": "not_whitelisted"}
    if top_score < accept_i:
        return {**result, "accepted": False, "reason": "below_threshold"}
    if margin < margin_i:
        return {**result, "accepted": False, "reason": "margin_too_small"}
    if neg_gap < EMBED_NEG_GAP:
        return {**result, "accepted": False, "reason": "negative_too_close"}
    return {**result, "accepted": True, "reason": "accepted"}


# 同一句话在群里反复出现很常见：路由结果只依赖 (问题, 阈值, 后端)，
# 加一个有界 LRU 避免重复做 n-gram/embedding 计算。后端变化时 key 随之变化。
_ROUTE_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_ROUTE_LOCK = threading.Lock()
_ROUTE_CACHE_MAX = int(os.getenv("ROUTE_CACHE_MAX", "512"))


def route(question: str, *, accept_threshold: float | None = None,
          margin_threshold: float | None = None,
          use_embedding: bool = True) -> dict:
    """返回 {intent, score, margin, accepted, candidates, matched_example,
    reason, backend, neg_margin}。

    accepted=True 表示可以跳过意图大模型直接采用该意图。
    backend: ngram / embedding / none（embedding 未启用或不可用时为 ngram）。
    """
    q = (question or "").strip()
    empty = {"intent": None, "score": 0.0, "margin": 0.0, "accepted": False,
             "candidates": [], "matched_example": "", "reason": "empty",
             "backend": "none", "neg_margin": 0.0}
    if not q:
        return empty
    accept = ACCEPT_THRESHOLD if accept_threshold is None else accept_threshold
    margin_min = MARGIN_THRESHOLD if margin_threshold is None else margin_threshold
    key = (q, accept, margin_min, use_embedding, embeddings.backend_name())
    with _ROUTE_LOCK:
        hit = _ROUTE_CACHE.get(key)
        if hit is not None:
            _ROUTE_CACHE.move_to_end(key)
            return dict(hit)

    def finish(result: dict) -> dict:
        with _ROUTE_LOCK:
            _ROUTE_CACHE[key] = dict(result)
            _ROUTE_CACHE.move_to_end(key)
            while len(_ROUTE_CACHE) > _ROUTE_CACHE_MAX:
                _ROUTE_CACHE.popitem(last=False)
        return result

    ng = _ngram_route(q, accept, margin_min)
    if ng["accepted"]:
        return finish({**ng, "backend": "ngram", "neg_margin": 0.0})
    if not use_embedding:
        return finish({**ng, "backend": "ngram", "neg_margin": 0.0})
    er = _embed_route(q)
    if er is None:
        return finish({**ng, "backend": "ngram", "neg_margin": 0.0})
    return finish(er)


def warmup() -> None:
    """启动阶段同步预热 embedding，固定路由后端。

    之前用后台线程预热，首条消息走 n-gram（阈值 0.5/0.06），预热后走
    embedding（0.62/0.01），同一问题在启动前后可能得到不同判定。
    同步预热发生在监听启动之前，只影响启动耗时，不影响首条消息延迟。
    """
    embeddings.warmup_sync()


def reset_cache() -> None:
    """清空示例向量缓存（后端切换或测试时使用）。"""
    global _EX_VECS, _NEG_VECS
    with _VEC_LOCK:
        _EX_VECS = None
        _NEG_VECS = None
    with _ROUTE_LOCK:
        _ROUTE_CACHE.clear()
