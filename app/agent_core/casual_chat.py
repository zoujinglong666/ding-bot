"""独立闲聊域：寒暄、吐槽调侃、基于群聊的人物画像（含群体画像）。

2026-12-08 新增：
原因：吐槽/调侃和人物画像都属于“群内轻松交流”，此前画像被拆成独立意图，
和通讯录档案混在一起，导致「分析性格」误走查档案。现在统一收进 chitchat，
用 casual_mode 区分处理方式，通讯录工具永远不进入闲聊域。

2026-12-14 去词表：
闲聊子模式不再用 `性格/画像/吐槽/调侃…` 词表判定。模型给出的
`slots.casual_mode` 是第一优先级；没有模型信号时由 `semantic_labels`
按示例语义相似度兜底，置信不足返回 social/不猜。群体画像同样只看模型
`target_type=group` 或语义相似度，不再枚举「群里所有人/每个人/大家」。
"""
from __future__ import annotations

from app.agent_core.semantic_labels import SemanticPattern, classify

CASUAL_MODE_SOCIAL = "social"
CASUAL_MODE_BANTER = "banter"
CASUAL_MODE_PERSONA = "persona_observation"
CASUAL_MODES = {CASUAL_MODE_SOCIAL, CASUAL_MODE_BANTER, CASUAL_MODE_PERSONA}

# 兼容旧调用点的名字；内部已是语义判别，不再是正则词表。
PERSONA_RE = SemanticPattern("casual", ("persona", "group_persona"), min_score=0.52)
PERSONA_SOURCE_RE = SemanticPattern("casual", ("persona", "group_persona"), min_score=0.52)
BANTER_RE = SemanticPattern("casual", ("banter",), min_score=0.52)
SOCIAL_GREETING_RE = SemanticPattern("casual", ("social",), min_score=0.52,
                                     max_chars=16)

# 纯寒暄：整句只有问候/感谢/告别/语气词，没有任务诉求。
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
    """判断闲聊子模式；模型显式给值优先，否则按语义相似度兜底。"""
    slot = str(as_slots_dict(slots).get("casual_mode") or "").strip()
    if slot in CASUAL_MODES:
        return slot
    result = classify(str(question or ""), "casual", min_score=0.52, default="none")
    if result.label in ("persona", "group_persona"):
        return CASUAL_MODE_PERSONA
    if result.label == "banter":
        return CASUAL_MODE_BANTER
    return CASUAL_MODE_SOCIAL


def is_persona(question: str, slots: dict | None = None) -> bool:
    return detect_casual_mode(question, slots) == CASUAL_MODE_PERSONA


def persona_target(question: str, slots: dict | None = None) -> str:
    data = as_slots_dict(slots)
    return str(data.get("target_name") or data.get("target_ref")
               or data.get("target") or data.get("person") or "").strip()


def persona_target_is_group(question: str, slots: dict | None = None) -> bool:
    """是否要按「群体」做画像。

    判定顺序（真智能优先，不枚举群体词）：
    1. 模型明确给出 `slots.target_type`：group → True，person/bot/dept/org → False；
    2. 已解析出具体人名 → False，避免把单人画像扩成全群；
    3. 语义相似度兜底：只有 group_persona 标签成立才 True。
    """
    data = as_slots_dict(slots)
    target_type = str(data.get("target_type") or "").strip().lower()
    if target_type == "group":
        return True
    if target_type in ("person", "bot", "dept", "org"):
        return False
    if persona_target(question, data):
        return False
    # 没有模型 target_type 时，群体画像的语义置信必须明显高于单人画像：
    # 「分析一下性格画像」缺人名时不能被当成群体请求。
    result = classify(str(question or ""), "casual", min_score=0.75, default="none")
    return result.label == "group_persona"
