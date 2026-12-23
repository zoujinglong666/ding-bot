# -*- coding: utf-8 -*-
"""长期记忆写入门禁：防止 LLM 生成的结论未经锚定就变成"已审核事实"。

2026-12-04 代码排查确认的幻觉传递闭环：
  LLM 生成 memory_save.content → 管理员免审核 approve → 注入 system prompt "直接采用"。
本模块在写入前校验：
  - Fact 类：content 里的可核验字段值必须逐字出现在用户原话或本轮工具证据里；
  - Preference/Decision/Task：只要求 content 与用户原话有 2-gram 重叠（约定类允许改写）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.agent_core.common.text import (
    CLAIM_VALUE_STOP, MEMORY_CLAIM_FIELDS, iter_claims,
)

_NUMBER_RE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{3,}元|\d{3,}人|\b\d{5,}\b")


def _claims(text: str) -> list[tuple[str, str]]:
    """抽出「字段名: 取值」断言。

    字段断言行的解析只有一份实现（app.agent_core.common.text.iter_claims）；
    记忆门禁的口径是：字段名后冒号可有可无，取值 2~24 字，遇 ，。；、 截断。
    """
    return iter_claims(text, fields=MEMORY_CLAIM_FIELDS, require_colon=False,
                       value_min=2, value_max=24, value_stop=CLAIM_VALUE_STOP)


@dataclass(frozen=True)
class MemoryGuardResult:
    allowed: bool
    reason: str
    evidence_refs: list[str]
    confidence: str
    assertion_type: str


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _bigrams(text: str) -> set[str]:
    grams: set[str] = set()
    for token in re.findall(r"[\u4e00-\u9fa5a-z0-9]+", _norm(text)):
        if len(token) <= 2:
            grams.add(token)
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


def check_memory_write(content: str, kind: str, question: str,
                       evidence: list[dict] | None) -> MemoryGuardResult:
    """校验一条记忆是否有据可溯。

    kind=Fact 时最严格：带标签的事实值、日期/金额/人数/长数字必须出现在
    用户原话或任一成功工具证据 result 中，否则拒绝。
    """
    content = str(content or "").strip()
    q = str(question or "").strip()
    ev = [e for e in (evidence or []) if isinstance(e, dict)]
    basis = q + "\n" + "\n".join(str(e.get("result") or "") for e in ev)
    basis_norm = _norm(basis)
    refs = [str(e.get("id") or "") for e in ev if e.get("id")]

    if not content:
        return MemoryGuardResult(False, "内容为空", [], "unverified", "empty")

    if str(kind or "").strip().capitalize() == "Fact":
        claims = [value for _key, value in _claims(content)]
        numbers = [m.group(0) for m in _NUMBER_RE.finditer(content)]
        unsupported = [c for c in claims + numbers if _norm(c) and _norm(c) not in basis_norm]
        if unsupported:
            return MemoryGuardResult(
                False,
                "事实类记忆含未经核验的字段/数字：" + "、".join(unsupported[:5])
                + "；请只记用户明确说过或工具查到的内容",
                refs, "unverified", "model_inference")
        # 2026-12-08 修复：带字段标签的记忆也检查“额外自然语言结论”。
        # 原因：旧逻辑只要字段值逐字命中就放行，同一条 Fact 里追加的
        # “且经常无偿加班”等无证据结论会绕过整句核验进入长期记忆。
        if claims:
            extra = _norm(content)
            removable = list(claims) + list(numbers) + [
                key for key, _value in _claims(content)]
            for token in sorted(set(removable), key=len, reverse=True):
                if token:
                    extra = extra.replace(_norm(token), "")
            extra = re.sub(r"[\s:：,，。;；、/|]+", "", extra)
            if len(extra) >= 4 and not (_bigrams(extra) & _bigrams(basis)):
                return MemoryGuardResult(
                    False, "事实类记忆含字段之外且与用户原话/证据无关的结论：" + extra[:24],
                    refs, "unverified", "model_inference")
        # 无字段标签的自然语言事实（如「张三在市场中台」）：要求整句/主要短语
        # 逐字出现在用户原话或工具证据里，否则就是模型自行改写的幻觉。
        if not claims:
            content_norm = _norm(content)
            phrases = [p for p in re.split(r"[，。；、,;/\n]", content_norm) if len(p) >= 4]
            if phrases and not any(p in basis_norm for p in phrases):
                return MemoryGuardResult(
                    False, "事实类记忆与用户原话/工具证据无逐字重叠，疑似模型自行推断",
                    refs, "unverified", "model_inference")
        return MemoryGuardResult(True, "事实字段已锚定用户原话或工具证据",
                                 refs, "grounded", "user_statement")

    # Preference/Decision/Task：约定类允许 LLM 改写，但必须与用户原话有实质重叠，
    # 且不能凭空出现证据里的具体事实值。
    overlap = _bigrams(content) & _bigrams(q)
    if q and not overlap:
        return MemoryGuardResult(
            False, "约定类记忆与用户本轮表述无共同内容，疑似模型自行推断",
            refs, "unverified", "model_inference")
    return MemoryGuardResult(True, "约定类记忆与用户表述一致",
                             refs, "asserted", "user_statement")


def detect_memory_conflicts(memories: list[dict], evidence: list[dict] | None) -> list[str]:
    """召回冲突检测：Fact 类记忆的可核验字段与工具结果实质比对。

    只报告"记忆里有、证据里出现了同类字段但值不一致"的冲突——
    证据没覆盖的字段不算冲突（只是未核验），避免误报。
    """
    ev = [e for e in (evidence or []) if isinstance(e, dict)]
    ev_text = _norm("\n".join(str(e.get("result") or "") for e in ev))
    if not ev_text:
        return []
    conflicts: list[str] = []
    for mem in memories:
        if str(mem.get("kind") or "") not in {"Fact", "Preference"}:
            continue
        content = str(mem.get("content") or "")
        for key, val in _claims(content):
            val_norm = _norm(val)
            if not val_norm or val_norm in ev_text:
                continue
            # 同类字段在证据里出现了不同的值 → 冲突
            for _ekey, evalue in iter_claims(
                    ev_text, fields=re.escape(key), require_colon=True,
                    value_min=2, value_max=24, value_stop=CLAIM_VALUE_STOP):
                if _norm(evalue) != val_norm:
                    conflicts.append(
                        f"长期记忆「{content[:40]}」中的{key}={val} 与本轮工具结果"
                        f"{key}={evalue} 冲突，请以工具结果为准")
                    break
    return list(dict.fromkeys(conflicts))
