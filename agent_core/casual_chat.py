"""独立闲聊域：寒暄、吐槽调侃、基于群聊的人物画像。

2026-12-08 新增：
原因：吐槽/调侃和人物画像都属于“群内轻松交流”，此前画像被拆成独立意图，
和通讯录档案混在一起，导致「分析性格」误走查档案。现在统一收进 chitchat，
用 casual_mode 区分处理方式，通讯录工具永远不进入闲聊域。

2026-12-08 归并：
寒暄词表 / 吐槽调侃 / 画像 三类判定原本分散在 agent_intent.py 与本模块，
同一份正则在两处各改一半会漂移。现在全部收敛到本模块：
- SOCIAL_GREETING_RE：纯寒暄（你好/谢谢/在吗/晚安…）
- BANTER_RE：吐槽调侃玩笑
- PERSONA_RE / PERSONA_SOURCE_RE：人物画像与其证据来源
其它模块只允许引用这里的符号，不再自行定义闲聊正则。
"""
from __future__ import annotations

import re

CASUAL_MODE_SOCIAL = "social"
CASUAL_MODE_BANTER = "banter"
CASUAL_MODE_PERSONA = "persona_observation"
CASUAL_MODES = {CASUAL_MODE_SOCIAL, CASUAL_MODE_BANTER, CASUAL_MODE_PERSONA}

PERSONA_RE = re.compile(
    r"(性格|画像|人设|脾气|为人|处事风格|沟通风格|做事风格|说话风格|什么样的人|怎样的人)")
PERSONA_SOURCE_RE = re.compile(
    r"(根据|基于|从|看|查|翻|结合).{0,8}(聊天记录|群聊记录|聊天内容|群消息|发言)")
BANTER_RE = re.compile(
    r"(吐槽|调侃|开涮|开(?:个|一个)?玩笑|逗一逗|奚落|揶揄|"
    r"说说.{0,12}(可笑|搞笑|有趣|槽点)|"
    r"(可笑|搞笑|有趣|槽点).{0,12}(之处|地方|点))")
# 纯寒暄：整句只有问候/感谢/告别/语气词，没有任务诉求。
# 用 fullmatch 语义（^...$）而不是 search，避免「谢谢，帮我看下报销」被当成纯寒暄。
SOCIAL_GREETING_RE = re.compile(
    r"^(你好|您好|hi|hello|在吗|在不在|谢谢|感谢|多谢|早上好|中午好|下午好|晚上好|晚安|再见|拜拜|"
    r"哈+|嗯+|哦+|ok|好的|收到)[!！。,.，~～\s]*$", re.I)

CASUAL_SYSTEM_PROMPT = """<role>你是群里的老朋友，负责接住轻松的闲聊。</role>
<rules>
- 语气自然、简短，有一点点幽默感，不端着。
- 吐槽和调侃只针对可观察的言行，不攻击外貌、家庭、健康、性别、地域。
- 不查通讯录，不编造职位、部门、关系等事实。
- 需要事实依据时，明确说“这个我不清楚”，不要顺着玩笑编。
- 不输出分析过程，直接给群里能读的一句话回应。
</rules>"""


def as_slots_dict(slots) -> dict:
    """模型可能把 slots 直接吐成字符串/数组/数字，统一收敛成 dict 再读。

    反例：`{"intent": "chitchat", "slots": ["social"]}` 曾让
    `dict(slots or {})` 抛 ValueError，整条意图链路 500。
    """
    return dict(slots) if isinstance(slots, dict) else {}


def detect_casual_mode(question: str, slots: dict | None = None) -> str:
    """判断闲聊子模式；模型显式给值优先，否则按语义兜底。"""
    slot = str(as_slots_dict(slots).get("casual_mode") or "").strip()
    if slot in CASUAL_MODES:
        return slot
    q = str(question or "")
    if PERSONA_RE.search(q) or PERSONA_SOURCE_RE.search(q):
        return CASUAL_MODE_PERSONA
    if BANTER_RE.search(q):
        return CASUAL_MODE_BANTER
    return CASUAL_MODE_SOCIAL


def is_persona(question: str, slots: dict | None = None) -> bool:
    return detect_casual_mode(question, slots) == CASUAL_MODE_PERSONA


def persona_target(question: str, slots: dict | None = None) -> str:
    data = as_slots_dict(slots)
    return str(data.get("target_name") or data.get("target_ref")
               or data.get("target") or data.get("person") or "").strip()
