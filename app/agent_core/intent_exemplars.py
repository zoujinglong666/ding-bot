# -*- coding: utf-8 -*-
"""意图标注示例检索（借鉴 semantic-router 的 utterance / Rasa 的训练样例）。

LLM 意图分类器每轮只看当前问题，遇到长尾说法容易漂移。这里维护一组
「问法 → intent」短示例，按字符 n-gram 相似度检索 top-k 注入 prompt，
让模型看到相似说法的标注，而不是继续往规则层堆正则。

为什么不用 embedding 检索：
- 意图识别本身已经要调一次 LLM，再加一次 embedding 会抬高延迟；
- 示例都是短句，字符 bigram 足够区分，且完全离线、可单测、无外部依赖；
- 相似度只用于「挑示例」，不直接决定意图，误召回不会越权。

与 semantic-router 的关系：
- 它用 route utterances + 向量索引做 fast route；
- 这里把同一套「用示例表达意图」的思路用在 LLM prompt 上，
  规则/向量层仍然是快路径，开放语义仍由 LLM 最终裁决。
"""
from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]+")

# 每个意图保留少量高覆盖问法。新增 badcase 时优先补这里，而不是加正则。
INTENT_EXEMPLARS: dict[str, tuple[str, ...]] = {
    "person_profile": (
        "张三是什么职位", "李四在哪个部门", "王五是谁",
        "吴十是不是老板", "陈七是干什么的", "李四是负责人吗",
    ),
    # 2026-12-08 新增正反例：动作模式/数据源不同的语义必须有独立示例。
    "leave_query": (
        "查看我的请假", "我的请假进度", "查一下请假记录", "我发起的审批有哪些",
    ),
    "leave_create": (
        "我要请假", "明天请一天病假", "帮我提交调休", "申请年假",
    ),
    "document_send": (
        "找利益申报文件发群里", "把社保文档发到本群", "查制度并发群里", "找附件发这里",
    ),
    "role_members": (
        "行政主管是谁", "有哪些前端工程师", "产品经理有哪几位",
        "我们公司有几个女运维", "公司有多少个女产品经理", "谁在做运维",
        "谁是HRBP", "谁是法务专员", "谁是数据分析师", "后端负责人是哪位",
    ),
    "dept_members": (
        "研发中心有哪些人", "市场部有多少人", "前端组有谁", "财务部成员名单",
        "运维中心都有谁", "测试组有哪些成员",
    ),
    "executives": (
        "高管有哪些", "管理层都有谁", "领导班子成员", "决策层都是谁",
        "公司的高管全部列出来",
    ),
    "leader": (
        "我的主管是谁", "张三的上级是谁", "我的汇报线是什么", "李四归谁管",
        "赵六的部门负责人是谁",
    ),
    "relationship": (
        "王五是不是我的上级", "我是不是张三的上级", "李四算不算我的主管",
    ),
    "self_attribute": (
        "我的部门是什么", "我的职位", "我的工号是多少", "我在哪个部门",
    ),
    "document_qa": (
        "找一下排期文档", "总结一下这份需求文档", "把文档链接发群里", "读一下验收标准",
        "帮我看看那份需求文档讲了啥", "把会议纪要文档发我", "搜一下产品文档里的接口定义",
    ),
    "calendar": (
        "我今天有什么日程", "明天几点开会", "帮我约个会", "查一下本周日程",
    ),
    "minutes": (
        "上周产品评审会的结论", "找一下会议纪要", "昨天评审会说了什么",
    ),
    "knowledge": (
        "报销流程是什么", "请假制度怎么规定的", "年假有几天", "公司的安全规范",
        "绩效问题应该问哪个HR",
        # 按群聊内容找某人（谁说过/做过X）：动词不可枚举，用几条代表问法让模型
        # 学会归到知识/取证域，而不是只认「群里几个人」的群成员列表快路径。
        # badcase 2026-12-14：「谁吃过鱼」被误判 group_members 答成成员名单。
        "群里谁说过这个", "谁提过那个方案", "谁吃过鱼", "谁用过这个工具",
        "哪位成员去过北京", "群里谁买过这个",
    ),
    "work_chat_export": (
        "导出 2026-12-01 18:30 到 23:59 张三的工作聊天记录",
        "列出 12月1日 18:30 之后张三的工作消息",
        "查一下工作日 18:30 以后我和李四的工作聊天记录",
        "导出历史日期 2026-11-30 18:30 到 24:00 陈潘的工作沟通",
    ),
    "contact_info": (
        "张三的手机号", "李四的邮箱发我", "他的联系方式", "高管的联系电话",
    ),
    "action": (
        "帮我建个待办", "把结果发到群里", "帮我请假", "给张三发个私聊",
        "提醒我下午三点开会", "安排一个日程", "把这份纪要发给李四",
        "审批一下这个申请", "记一下：明天交周报",
        # 2026-12-12：通知/@ 全员是写操作，与「群里几个人」查询动作模式不同。
        "通知群里每个人", "群里每个人艾特一遍", "艾特一下所有人",
        "艾特群里所有人 说新年快乐", "通知大家上班", "提醒群里所有人",
    ),
    "chitchat": (
        "你好", "谢谢", "在吗", "最近怎么样", "辛苦了", "哈哈",
        "今天好累啊", "吐槽一下某人", "开个玩笑", "晚安，好梦",
        "分析陈潘的性格画像", "根据聊天记录评价一下某人",
        "看看张三的沟通风格", "从群聊说说李四是什么样的人",
        # 第二人称问助手本人的私生活/属性是玩笑，不是通讯录查询。
        # badcase：模型把「你」当成当前用户，查成提问人的档案卡片。
        "你老婆是谁", "你有对象吗", "你今年多大",
    ),
    "general": (
        "你怎么看这件事", "帮我分析一下", "这个方案有什么风险", "解释一下这个概念",
    ),
    "web_search": (
        "搜一下最新新闻", "今天天气怎么样", "帮我百度一下", "查一下最新政策",
    ),
    "code_qa": (
        "PlusTable 怎么用", "v-hasPermi 用法", "PlusPage 分页参数",
        "DataSelect 怎么配置", "公共组件有哪些",
        "PlusTable 分页参数怎么配", "PlusPage 怎么用",
    ),
    "image_gen": (
        "画一只猫", "生成一张海报", "帮我做个头像", "画一幅未来城市",
        "来一张养眼的图片",
    ),
    "image_batch": (
        "给群里每个人生成头像", "按成员画像批量生成图片",
    ),
    "build": (
        "构建 dev", "重新构建", "跑一下流水线", "发布到测试环境",
        "把 uat 分支构建一下", "触发一次 dev 构建", "看看上次构建日志",
        "流水线跑起来", "打包测试环境",
    ),
    "multi_task": (
        "先查文档再总结", "1. 解释原理 2. 画个图 请回答以上问题",
        "查一下张三的部门，顺便看看他的联系方式", "先统计发言再告诉我谁没来",
        "这两个问题一起回答",
    ),
    "unspoken": (
        "今天谁没发言", "谁在潜水", "谁没冒泡", "哪些人一直没说话",
        "谁没说话", "有谁没发言", "今天谁没冒泡",
    ),
    "speaker_stats": (
        "今天谁发言最多", "统计一下大家的发言数", "谁最活跃", "每个人发言几条",
        "谁说话最多", "发言量排名", "今天发言统计", "谁发的消息最多",
    ),
    "redpacket": (
        "谁发了红包", "红包记录", "今天谁发红包", "红包名单",
        "红包统计", "群里谁发过红包",
    ),
    "whole_org": (
        "全集团多少人", "全公司有多少人", "全员名单", "公司一共多少人",
        "把公司所有人都列出来", "整个集团有多少人", "全公司人数",
        "列出全公司所有人", "公司所有人名单",
    ),
    "group_members": (
        "群里几个人", "本群多少人", "群里有谁", "这个群多少人",
        "群成员有哪些", "当前群一共多少人", "这个群里都有谁",
    ),
    # 群主/最高负责人是确定性快路径意图，虽不常由模型直接输出，也必须在示例表登记，
    # 否则「工具白名单只能覆盖已注册意图」门禁会把它们当成幽灵意图。
    "group_owner": (
        "群主是谁", "这个群的群主是谁", "本群群主叫什么",
    ),
    "top_leader": (
        "公司最高负责人是谁", "谁是公司的老板", "集团一把手是谁",
    ),
}


def _grams(text: str) -> tuple[set[str], set[str]]:
    """返回 (1-gram, 2-gram) 集合，与语义路由层保持同样的中文近似方式。"""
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


def similarity(a: str, b: str) -> float:
    """2-gram 为主、1-gram 兜底；短问句里 2-gram 更贴近语义。"""
    ua, ba = _grams(a)
    ub, bb = _grams(b)
    return 0.7 * _jaccard(ba, bb) + 0.3 * _jaccard(ua, ub)


# 一句话区分，仅在「两个意图得分接近」时注入，避免模型靠字面重叠乱猜。
# 这里只存文案；意图清单的唯一数据源是上面的 INTENT_EXEMPLARS。
_HINT_TEXT: dict[str, str] = {
    "unspoken": "找没发言/潜水的人（否定语义）",
    "speaker_stats": "统计发言量、活跃度、排名（肯定语义）",
    "person_profile": "某人的身份/职位/部门/是否领导，依据通讯录",
    "leave_query": "查看已有请假/审批记录，不创建新请假",
    "leave_create": "发起新的请假申请，需收齐字段并确认",
    "document_send": "找文档并发到群/会话，区别于只搜索",
    "self_attribute": "提问者本人的部门/职位/工号/主管",
    "leader": "某人的上级、汇报线、部门负责人",
    "relationship": "两个人之间是否上下级",
    "role_members": "按岗位找人（谁在做 X / 有几个 X）",
    "dept_members": "按部门找人（X 部有哪些人 / 多少人）",
    "executives": "高管、管理层、领导班子这类职位集合",
    "group_members": "本群成员或群人数",
    "whole_org": "全集团/全公司总人数或全员名单（总人数直答；名单/逐人计算用 contacts org_members 取数）",
    "contact_info": "手机号、邮箱、联系方式",
    "work_chat_export": "管理员按人+时间范围导出下班后（18:30 之后）工作聊天记录，只保留工作相关",
    "knowledge": "公司制度、流程、规定类问答",
    "minutes": "会议纪要、评审结论",
    "document_qa": "具体某份文档的查找、总结、导出",
    "code_qa": "前端仓库组件/指令/hook 的用法与参数",
    "general": "开放问题，需要自行决定查什么证据再分析；不含寒暄闲聊",
    "chitchat": "闲聊域唯一入口：寒暄问候、情绪、吐槽调侃、依据群聊的人物画像",
    "web_search": "需要联网检索的公开信息",
    "calendar": "日程、会议、闲忙",
    "action": "发消息、建待办、请假、触发构建等写操作",
    "build": "Jenkins 构建的触发与查询",
    "image_gen": "生成一张或多张图片",
    "image_batch": "按群成员批量生成图片",
    "multi_task": "一句话里有多个独立诉求，需要拆解",
    "redpacket": "群红包记录与名单",
    "group_owner": "当前群的群主是谁，只读群信息",
    "top_leader": "公司最高负责人/一把手，区别于直属主管",
}

# 意图清单与区分说明全部从 INTENT_EXEMPLARS 派生：新增意图只需在示例表里登记，
# 漏写区分说明会在 import 期直接报错（fail fast），不会再出现几份清单悄悄漂移。
INTENT_HINTS: dict[str, str] = {
    intent: _HINT_TEXT[intent] for intent in INTENT_EXEMPLARS
}
ALLOWED_INTENTS: frozenset[str] = frozenset(INTENT_EXEMPLARS)


def all_intents() -> tuple[str, ...]:
    """当前系统支持的全部意图（唯一数据源 = INTENT_EXEMPLARS）。"""
    return tuple(INTENT_EXEMPLARS)


# 「易混淆」判定的两个阈值：分数差与最低分
AMBIGUOUS_MARGIN = 0.06
AMBIGUOUS_MIN_SCORE = 0.12


def _best_per_intent(question: str,
                     min_score: float = 0.12) -> list[tuple[float, str, str]]:
    """每个意图只保留最高分示例，按分数降序返回 [(score, intent, example)]。"""
    q = (question or "").strip()
    if not q:
        return []
    scored: list[tuple[float, str, str]] = []
    for intent, examples in INTENT_EXEMPLARS.items():
        best, best_example = 0.0, ""
        for example in examples:
            score = similarity(q, example)
            if score > best:
                best, best_example = score, example
        if best >= min_score:
            scored.append((best, intent, best_example))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def retrieve_examples(question: str, k: int = 6, max_per_intent: int = 1,
                      min_score: float = 0.12) -> list[tuple[str, str]]:
    """按相似度返回 [(问法, intent)]，每个意图最多取 max_per_intent 条。

    低于 min_score 的示例不注入：宁可少给，不要把不相关示例塞进 prompt
    把模型带偏。
    """
    if k <= 0:
        return []
    scored = _best_per_intent(question, min_score=min_score)
    picked: list[tuple[str, str]] = []
    per_intent: dict[str, int] = {}
    for score, intent, example in scored:
        if per_intent.get(intent, 0) >= max_per_intent:
            continue
        per_intent[intent] = per_intent.get(intent, 0) + 1
        picked.append((example, intent))
        if len(picked) >= k:
            break
    return picked


def ambiguous_intents(question: str, margin: float = AMBIGUOUS_MARGIN,
                      min_score: float = AMBIGUOUS_MIN_SCORE,
                      limit: int = 3) -> list[tuple[str, str]]:
    """返回与最高分咬得很紧的意图 [(intent, 区分说明)]，供 prompt 做对比。

    借鉴 semantic-router 的 margin 思想：分差太小说明「这句话两可」，
    此时把两者的区别点摆给模型看，比塞更多正面示例更有效。
    """
    scored = _best_per_intent(question, min_score=min_score)
    if len(scored) < 2:
        return []
    top = scored[0][0]
    near = [(intent, score) for score, intent, _ in scored
            if top - score <= margin and score >= min_score]
    if len(near) < 2:
        return []
    out: list[tuple[str, str]] = []
    for intent, _ in near[:limit]:
        hint = INTENT_HINTS.get(intent)
        if hint:
            out.append((intent, hint))
    return out


def format_exemplars(question: str, k: int = 6) -> str:
    """格式化为 prompt 片段：相似示例 + 必要时追加易混淆对比。

    无匹配返回空串（不注入空标题，避免 prompt 里出现空段落）。
    """
    items = retrieve_examples(question, k=k)
    if not items:
        return ""
    lines = [f"- {example} → {intent}" for example, intent in items]
    rivals = ambiguous_intents(question)
    if len(rivals) >= 2:
        lines.append("易混淆对比（本题两者得分接近，按语义选一个）：")
        lines += [f"- {intent}：{hint}" for intent, hint in rivals]
    return "\n".join(lines)
