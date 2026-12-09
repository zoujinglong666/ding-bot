# -*- coding: utf-8 -*-
"""覆盖校验：一条消息里的多个诉求是否都答复了（AGENTS.md I2 的唯一归属点）。

背景：此前「漏答」由三处各自判断——reply_bot 的分句正则、policy 分支的子问题
补答、render.ensure_answer_complete 的覆盖校验。三套逻辑语义重叠又互相不知道，
于是出现「产品经理名单 + 按姓氏写歌」只答一半的事故。

这里只保留一个判定入口 `resolve_gaps()`：
1) 先按分句 + 已答实体剔除，判断是否还有未被覆盖的子句（精确、不会重复作答）；
2) 分句判不出时，再用意图阶段的 sub_questions 做覆盖校验兜底（同一实体下的第二诉求）。
"""
from __future__ import annotations

import re
from typing import Callable

# 并列连词 / 分号 / 句号 / 换行，以及「中文前的空格」。
# 空格必须在切分范围内：用户常写成「产品经理有哪几个 按姓氏写首歌」，
# 只认连词会把整句当成一个诉求，后半句直接丢失。
_SENT_SPLIT_RE = re.compile(
    r"(?:以及|并且|还有|另外|同时|顺便|；|;|。|\n|\s+(?=[\u4e00-\u9fa5]))")
_POLITE_ONLY_RE = re.compile(r"^(谢谢|感谢|好的|收到|辛苦了|嗯+|ok)[!！。.]*$", re.I)
# 纯问句残片（「有哪几个」之类）不是独立诉求，不能当成剩余子句再问一遍
_ASK_ONLY_RE = re.compile(
    r"^(?:分别)?(?:是)?(?:有|都有|是)?(?:哪几个|哪几位|几个|几位|多少个|多少位|多少人|"
    r"哪些|谁|什么|咋样|怎么样|呢|吗|了|的)[呢吗啊呀了]?$")
# 「我们部门」这类代词不是可用来剔除子句的实体
_PRONOUN_ENTITIES = {"我们部门", "你们部门", "本人", "群主", "他们", "她们"}


def split_clauses(question: str, min_len: int = 3) -> list[str]:
    """把一条消息切成候选诉求片段（只做格式切分，不判断语义）。"""
    parts = [p.strip(" ，,、。；;！!？?") for p in _SENT_SPLIT_RE.split(str(question or ""))]
    return [p for p in parts if len(p) >= min_len]


def answered_entities(slots: dict | None) -> list[str]:
    """已由确定性路径答掉的实体（岗位/部门/人名），用于剔除对应子句。"""
    slots = slots or {}
    raw = [str(slots.get(k) or "").strip()
           for k in ("role", "dept", "target", "person", "target_name")]
    return [e for e in raw if e and e not in _PRONOUN_ENTITIES]


def remaining_clauses(question: str, slots: dict | None, min_len: int = 3) -> str:
    """返回未被已答实体覆盖的剩余子句；空串表示整句已被覆盖。"""
    q = str(question or "")
    if not q.strip():
        return ""
    parts = split_clauses(q, min_len)
    if len(parts) < 2:
        return ""
    entities = answered_entities(slots)
    rest = [p for p in parts
            if not any(e in p for e in entities)
            and not _POLITE_ONLY_RE.match(p)
            and not _ASK_ONLY_RE.match(p)
            and re.search(r"[\u4e00-\u9fa5A-Za-z]", p)]
    joined = "，".join(rest)
    return joined if len(joined) >= 3 else ""


def missing_sub_questions(
    answer: str, sub_questions: list | None,
    verify: Callable[[str, list], list] | None = None,
) -> list[str]:
    """返回子问题清单里仍未被答复的条目文本。"""
    if not isinstance(sub_questions, list) or len(sub_questions) < 2:
        return []
    checker = verify
    if checker is None:
        from agent_intent import verify_task_completion as checker  # 延迟导入，避免循环
    try:
        pending = checker(str(answer or ""), sub_questions) or []
    except Exception:
        return []
    out: list[str] = []
    for sq in pending:
        text = str((sq or {}).get("text") or "").strip()
        if text and text not in out and len(text) >= 3:
            out.append(text)
    return out


def resolve_gaps(
    question: str, intent: dict | None, answer: str,
    verify: Callable[[str, list], list] | None = None,
) -> list[str]:
    """确定性答复之后还欠哪些诉求（统一入口）。

    优先分句判定（按实体剔除已答部分，避免把第一问再答一遍），
    分句判不出时再用 sub_questions 覆盖校验兜底。
    """
    intent = intent or {}
    slots = intent.get("slots") if isinstance(intent.get("slots"), dict) else {}
    rest = remaining_clauses(question, slots)
    if rest:
        return [rest]
    return missing_sub_questions(answer, intent.get("sub_questions"), verify)
