# -*- coding: utf-8 -*-
"""「这条消息是否在说我」语义判断层。

不用正则匹配别名/关键词——那会把「机器人这个话题」和「在跟机器人说话」混为一谈。
由模型判断消息与机器人的关系，输出结构化结果：
  relevance: direct（直接对我说话，即使没 @）/ about（在谈论我）/ none（与我无关）
  signal:    insult / question / ack / praise / neutral — 供成本模型直接消费的语义信号
  salience: 0~1，越高越值得接话
  reason: 一句话依据（进 Journal 可审计）

signal 是「从源头解决」的关键：语义判断在这里一次做完，
下游 speak_gate 只按结构化 signal 取成本，不再各自猜题型。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from collections.abc import Awaitable, Callable

from .json_extract import extract_json_obj

DIRECT = "direct"
ABOUT = "about"
NONE = "none"
_RELEVANT = frozenset({DIRECT, ABOUT})

# 语义信号：成本模型的输入，模型直接输出，不做关键词匹配
SIG_INSULT = "insult"      # 骂我/挑衅/贬低
SIG_QUESTION = "question"  # 直接问我事/求助
SIG_ACK = "ack"            # 回应我刚说的话/接着我的话
SIG_PRAISE = "praise"      # 夸我/正面评价
SIG_NEUTRAL = "neutral"    # 提及但无明显意图
_SIGNALS = frozenset({SIG_INSULT, SIG_QUESTION, SIG_ACK, SIG_PRAISE, SIG_NEUTRAL})

LLMFn = Callable[[str], Awaitable[str]]

SYSTEM = (
    "你是群聊里的「相关性判断器」，判断一条群消息和机器人（我）的关系。\n"
    "只输出 JSON：{\"relevance\": \"direct|about|none\", "
    "\"signal\": \"insult|question|ack|praise|neutral\", "
    "\"salience\": 0.0~1.0, \"reason\": \"一句话依据\"}\n"
    "核心原则：判断「这话是否在期待我回应」，而不是数人称代词。"
    "真人听到朋友当面说「你最近也不说话了」会自然接话——即使语法上像第三人称。\n"
    "规则：\n"
    "- direct：没有 @ 但仍直接对我说/问我、回应我刚说的话、让我做事、"
    "对我表达态度（夸/吐槽/调侃/抱怨/想念）。"
    "特别注意：话里带对我的情绪或期待——如「小助手最近也不说话了」"
    "「这机器人怎么哑巴了」「他好久没冒头了」当着我的面说——一律 direct，"
    "这是朋友在喊我，不是旁观评论。\n"
    "- about：第三人称谈论我但不期待我回应（如向新人介绍「这是小助手」、"
    "在别的话题里顺带提到我）。\n"
    "- none：纯闲聊、通知、链接、和我无关的话题，或只是说「机器人」这个通用词而非指我。\n"
    "【@ 对象铁律】@某人 ≠ 在喊我。只有当 @ 的对象是我的名字/别名时才可能是 direct；"
    "@别人（如 @其他机器人、@同事）后接「在吗/你好/来一下」都是在喊那个人，与我无关，一律 none。"
    "不要因为消息里有 @ 符号就当成对我的呼唤——必须看 @ 后面到底是谁。\n"
    "【多轮延续】若上下文里显示我刚问过一个问题、而这条消息像是在回答它"
    "（哪怕很短、没 @ 我、没提我名字），一律 direct 且 salience ≥ 0.8——"
    "这是对话的延续，我必须接住。\n"
    "拿不准时倾向 none，但凡话里带对我的情绪（抱怨/调侃/想念/表扬）"
    "一律 direct 且 salience ≥ 0.7——这是社交邀请，不回应反而失礼。\n"
    "signal 判定（只按语义，不做字面匹配）：\n"
    "- insult：骂我、贬低、挑衅、人身攻击。\n"
    "- question：直接向我提问或求助。\n"
    "- ack：回应/接我刚说的话，或对我刚做的事表态。\n"
    "- praise：夸我、正面评价。\n"
    "- neutral：只是提到我，没有上述明确意图。\n"
)


@dataclass(frozen=True)
class Relevance:
    relevance: str
    salience: float
    reason: str
    signal: str = SIG_NEUTRAL

    @property
    def relevant(self) -> bool:
        return self.relevance in _RELEVANT


def build_prompt(message: str, recent_context: str = "", robot_names: str = "") -> str:
    """把待判消息 + 少量上下文拼成 prompt；不含任何别名正则。"""
    return (
        f"{SYSTEM}\n"
        f"我的可能叫法（仅供参考，不是匹配规则）：{robot_names or '群里的AI助手'}\n"
        f"最近群聊上下文（未必与我有关）：\n{str(recent_context or '')[:600]}\n"
        f"待判断消息：\n{str(message or '')[:400]}\n"
    )


def parse(text: Any) -> Relevance:
    """解析模型输出（兼容 markdown code fence 与前后多余文字）；任何异常都判 none（fail-closed）。"""
    obj = extract_json_obj(text)
    if obj is None:
        return Relevance(NONE, 0.0, "判断输出无法解析")
    level = str(obj.get("relevance") or NONE).strip().lower()
    if level not in _RELEVANT:
        level = NONE
    try:
        salience = max(0.0, min(1.0, float(obj.get("salience") or 0)))
    except (ValueError, TypeError):
        salience = 0.0
    if level == NONE:
        salience = 0.0
    signal = str(obj.get("signal") or SIG_NEUTRAL).strip().lower()
    if signal not in _SIGNALS:
        signal = SIG_NEUTRAL
    reason = str(obj.get("reason") or "").strip()[:160]
    return Relevance(level, salience, reason, signal)


async def judge(message: str, llm_fn: LLMFn, *,
                recent_context: str = "", robot_names: str = "") -> Relevance:
    """判断一条消息是否与我相关；模型异常一律 none。"""
    try:
        raw = await llm_fn(build_prompt(message, recent_context, robot_names))
    except Exception:
        return Relevance(NONE, 0.0, "判断模型异常")
    return parse(raw)
