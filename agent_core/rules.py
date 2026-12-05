# -*- coding: utf-8 -*-
"""语义启发式规则登记表。

这里只放「猜用户意思」的正则，不放安全不变量。
每条规则都标注 category：
  - prior：低置信先验，模型可用时让位给模型决策
  - exempt：门禁豁免，仅供模型不可用时兜底
  - invariant：不变量，任何情况下都不能被模型覆盖（目前本表不放）
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from group_config import OTHER_BOT_NAME

_OTHER_BOT = re.escape(OTHER_BOT_NAME)


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    category: str
    purpose: str
    legacy: bool = True


RULES: dict[str, Rule] = {}


def register(name: str, pattern: str, category: str, purpose: str,
             flags: int = 0) -> re.Pattern[str]:
    compiled: re.Pattern[str] = re.compile(pattern, flags)
    RULES[name] = Rule(name=name, pattern=compiled, category=category,
                       purpose=purpose)
    return compiled


def get(name: str) -> re.Pattern[str]:
    rule = RULES.get(name)
    if rule is None:
        raise KeyError(f"未登记的语义规则: {name}")
    return rule.pattern


def matches(name: str, text: str) -> bool:
    return bool(get(name).search(str(text or "")))


def rule_hits(text: str) -> list[str]:
    return [name for name, rule in RULES.items()
            if rule.pattern.search(str(text or ""))]


def describe() -> list[dict]:
    return [{"name": r.name, "category": r.category, "purpose": r.purpose,
             "legacy": r.legacy} for r in RULES.values()]


# 门禁豁免：角色扮演、群聊统计等非人员事实问法
_FACT_GATE_EXEMPT = (
    r"(笑傲江湖|江湖|角色扮演|cosplay|假如|假设|如果.{0,20}(是|变成|来到)).{0,40}"
    r"(谁强|谁厉害|谁牛|分别是谁|分别是什么角色|角色)|"
    f"(你们两个|你俩|你和{_OTHER_BOT}).{{0,20}}(谁强|谁厉害|谁牛|分别是谁)|"
    r"(最多|最常|高频|频繁).{0,10}(提及|提到|点名|@).{0,10}"
    r"(人|外人|外部|非群成员|同事)")
register("fact_gate_exempt", _FACT_GATE_EXEMPT, "exempt",
         "非人员事实问法不进入人员门禁（模型可用时以模型意图为准）", re.I)

register("roleplay_compare",
         f"(你们两个|你俩|你和{_OTHER_BOT}|{_OTHER_BOT}和你).{{0,24}}"
         r"(谁强|谁厉害|谁牛|谁更强|分别是谁|分别是什么角色)|"
         r"(笑傲江湖|江湖).{0,24}(分别|谁强|谁厉害|角色)|"
         r"(五代十国|十国).{0,24}(谁强|谁厉害|谁牛|分别是谁|分别是哪个国家)",
         "prior", "趣味角色扮演比较", re.I)

register("other_bot_model",
         f"({_OTHER_BOT}|另一个机器人|对方机器人).{{0,24}}"
         r"(什么模型|用的什么模型|模型是什么|模型版本)",
         "prior", "他人内部模型信息固定话术", re.I)

register("multi_image",
         r"(每个人|所有人|大家|每人).{0,16}(动漫照|头像|画像|插画)|"
         r"(给|为).{0,12}(每个人|每人).{0,12}(画|绘|生成)",
         "prior", "批量头像任务", re.I)

register("mention_question",
         r"(最多|最常|高频|频繁).{0,10}(提及|提到|点名|@).{0,10}(人|外人|外部|非群成员|同事)|"
         r"(?:外人|外部人员|非群成员).{0,12}(最多|最常|谁)",
         "prior", "群聊被提及人统计", 0)

register("chat_correction",
         r"(放屁|不是吗|不对|说错|错了|瞎编|你刚才|刚刚|上一轮|明明)",
         "prior", "纠错型追问", 0)

register("v2_build_start",
         r"(查|找|定位|看看|看一下|复盘).{0,24}(?:最后|最近).{0,12}失败的构建|"
         r"失败的构建.{0,16}(?:查|找|定位|看看|看一下)",
         "prior", "V2 构建排障启动", 0)

register("v2_build_followup",
         r"(把|将).{0,24}(提交|commit|改动).{0,8}(也)?带上|"
         r"补上.{0,16}(提交|commit)|对应的提交",
         "prior", "V2 构建排障追问", re.I)

register("task_followup",
         r"(第二个|刚才|上面|那次|那一条|这个|它|对应的|"
         r"把.{0,16}也带上|把.{0,16}带上|补上|带上|继续|补充|还有|另外)",
         "prior", "跨轮接续线索", 0)

register("task_new",
         r"(查一下|查查|查找|找一下|找找|搜一下|搜一搜|谁|文档|日志|构建|失败|人员|同事|私聊)",
         "prior", "新任务线索", 0)
