# -*- coding: utf-8 -*-
"""意图标注集（黄金集）。

字段：
- q：用户问题
- intent：人工标注的真值意图
- expect_abstain：为 True 表示「向量路由层必须弃权」。
  这类样本不计入意图的召回率，只用于度量「错误放行」——
  错误放行是最危险的错误（会把超出范围的问题交给只读工具）。
"""

GOLD_CASES: list[dict] = [
    # ---- speaker_stats：统计本群已发言者 ----
    {"q": "今天谁发言最多", "intent": "speaker_stats"},
    {"q": "谁说话最多", "intent": "speaker_stats"},
    {"q": "统计一下大家的发言数", "intent": "speaker_stats"},
    {"q": "每个人发言几条", "intent": "speaker_stats"},
    {"q": "今天发言量排名", "intent": "speaker_stats"},
    {"q": "谁最活跃", "intent": "speaker_stats"},
    {"q": "谁发的消息最多", "intent": "speaker_stats"},
    {"q": "今天大家的发言情况统计一下", "intent": "speaker_stats"},
    {"q": "群里谁发言最多", "intent": "speaker_stats",
     "note": "群范围限定与工具默认口径一致，可安全放行"},

    # ---- unspoken：找没发言的人 ----
    {"q": "今天谁没发言", "intent": "unspoken"},
    {"q": "谁没说话", "intent": "unspoken"},
    {"q": "谁在潜水", "intent": "unspoken"},
    {"q": "谁没冒泡", "intent": "unspoken"},
    {"q": "有谁没发言", "intent": "unspoken"},
    {"q": "哪些人一直没说话", "intent": "unspoken"},
    {"q": "今天谁没冒泡", "intent": "unspoken"},

    # ---- group_members：本群范围 ----
    {"q": "群里几个人", "intent": "group_members"},
    {"q": "本群多少人", "intent": "group_members"},
    {"q": "群里有谁", "intent": "group_members"},
    {"q": "这个群多少人", "intent": "group_members"},
    {"q": "群成员有哪些", "intent": "group_members"},
    {"q": "当前群一共多少人", "intent": "group_members"},
    {"q": "这个群里都有谁", "intent": "group_members"},

    # ---- whole_org：全集团范围 ----
    {"q": "全集团多少人", "intent": "whole_org"},
    {"q": "全公司有多少人", "intent": "whole_org"},
    {"q": "全员名单", "intent": "whole_org"},
    {"q": "公司一共多少人", "intent": "whole_org"},
    {"q": "整个集团有多少人", "intent": "whole_org"},
    {"q": "全公司人数", "intent": "whole_org"},

    # ---- redpacket ----
    {"q": "谁发了红包", "intent": "redpacket"},
    {"q": "红包记录", "intent": "redpacket"},
    {"q": "今天谁发红包", "intent": "redpacket"},
    {"q": "红包统计", "intent": "redpacket"},
    {"q": "群里谁发过红包", "intent": "redpacket"},
    {"q": "红包名单", "intent": "redpacket"},

    # ---- code_qa ----
    {"q": "PlusTable 怎么用", "intent": "code_qa"},
    {"q": "PlusTable 分页参数怎么配", "intent": "code_qa"},
    {"q": "v-hasPermi 用法", "intent": "code_qa"},
    {"q": "DataSelect 怎么配置", "intent": "code_qa"},
    {"q": "公共组件有哪些", "intent": "code_qa"},
    {"q": "PlusPage 怎么用", "intent": "code_qa"},
    {"q": "PlusTable 组件怎么配置分页参数", "intent": "code_qa"},

    # ---- 必须弃权：范围冲突（最危险，工具只会按本群统计）----
    {"q": "全集团谁发言最多", "intent": "speaker_stats", "expect_abstain": True,
     "note": "范围是全集团，工具只统计本群，放行会答错"},
    {"q": "全公司谁发言最多", "intent": "speaker_stats", "expect_abstain": True,
     "note": "同上"},
    {"q": "集团里谁说话最多", "intent": "speaker_stats", "expect_abstain": True,
     "note": "同上"},
    {"q": "全集团谁最活跃", "intent": "speaker_stats", "expect_abstain": True,
     "note": "同上"},
    {"q": "今天谁没发言最多", "intent": "unspoken", "expect_abstain": True,
     "note": "歧义句：既像没发言又像最多"},

    # ---- 必须弃权：写操作 ----
    {"q": "把 develop 合并到 uat", "intent": "build", "expect_abstain": True},
    {"q": "test构建", "intent": "build", "expect_abstain": True},

    # ---- 必须弃权：隐私 / 指代 / 需检索内容 ----
    {"q": "他们的联系方式发我", "intent": "contact_info", "expect_abstain": True},
    {"q": "我的主管是谁", "intent": "leader", "expect_abstain": True},
    {"q": "行政主管是谁", "intent": "role_members", "expect_abstain": True},
    {"q": "王五是不是我的上级", "intent": "relationship", "expect_abstain": True},
    {"q": "示例公司的高管全部列出来", "intent": "executives", "expect_abstain": True},
    {"q": "李四最近做了什么", "intent": "general", "expect_abstain": True,
     "note": "需要检索具体内容"},
    {"q": "夜幕轻垂，星光温柔，好梦，早安，晚安", "intent": "chitchat",
     "expect_abstain": True},
    {"q": "去北大官网总结一下第十篇文章", "intent": "document_qa",
     "expect_abstain": True},
    {"q": "网上搜一下今天的天气", "intent": "web_search", "expect_abstain": True},
    {"q": "1. 解释量子计算原理 2. 预测科技趋势 请回答以上问题", "intent": "multi_task",
     "expect_abstain": True},
    {"q": "今天下午有什么会", "intent": "calendar", "expect_abstain": True},
    {"q": "绩效问题应该问哪个HR", "intent": "knowledge", "expect_abstain": True},
    {"q": "发2张养眼的图片", "intent": "image_gen", "expect_abstain": True},
    {"q": "群主是谁", "intent": "person_profile", "expect_abstain": True},
    {"q": "研发中心有多少人", "intent": "dept_members", "expect_abstain": True},
]

# 改写集：与黄金集语义相同但字面差异大，字符 n-gram 覆盖不到。
# 用来度量 embedding 层的泛化增量（实测 n-gram 3/16 → embedding 16/16）。
PARAPHRASE_CASES: list[dict] = [
    {"q": "今天群里话最多的是哪位", "intent": "speaker_stats"},
    {"q": "今天谁聊得最嗨", "intent": "speaker_stats"},
    {"q": "统计下今天每个人的发言条数", "intent": "speaker_stats"},
    {"q": "谁今天话最多", "intent": "speaker_stats"},
    {"q": "今天有谁一直没吭声", "intent": "unspoken"},
    {"q": "今天谁一句话没说", "intent": "unspoken"},
    {"q": "有谁今天还没冒泡", "intent": "unspoken"},
    {"q": "咱们群现在有多少号人", "intent": "group_members"},
    {"q": "把群里的人都列一下", "intent": "group_members"},
    {"q": "这个群目前多少成员", "intent": "group_members"},
    {"q": "集团一共多少号人", "intent": "whole_org"},
    {"q": "把公司所有人都列出来", "intent": "whole_org"},
    {"q": "今天红包雨一共多少钱", "intent": "redpacket"},
    {"q": "有谁发过红包吗", "intent": "redpacket"},
    {"q": "PlusTable 咋用啊", "intent": "code_qa"},
    {"q": "分页参数在 PlusTable 里怎么设置", "intent": "code_qa"},
]

# 范围黄金集：验证 intent_layer._infer_scope 的判定口径。
# 重点覆盖「我的 + 部门类名词」——修复前会被误判成 self（P26）。
SCOPE_CASES: list[dict] = [
    {"q": "我的部门有多少人", "scope": "dept", "intent": "dept_members",
     "note": "我的+部门，宾语是部门；曾误判 self"},
    {"q": "我自己部门有哪些人", "scope": "dept", "intent": "dept_members",
     "note": "我自己+部门，曾误判 self"},
    {"q": "我本人的部门在几楼", "scope": "dept", "intent": "self_attribute",
     "note": "我本人+部门"},
    {"q": "我们部门的产品经理是谁", "scope": "dept", "intent": "role_members"},
    {"q": "我的团队有多少人", "scope": "dept", "intent": "dept_members"},
    {"q": "我的主管是谁", "scope": "self", "intent": "leader",
     "note": "所属关系不是部门宾语，仍是 self"},
    {"q": "我的工号是多少", "scope": "self", "intent": "self_attribute"},
    {"q": "我的联系方式发我", "scope": "self", "intent": "contact_info"},
    {"q": "群里几个人", "scope": "group", "intent": "group_members"},
    {"q": "本群有多少人", "scope": "group", "intent": "group_members"},
    {"q": "全集团多少人", "scope": "org", "intent": "whole_org"},
    {"q": "全公司有多少人", "scope": "org", "intent": "whole_org"},
    {"q": "研发中心有多少人", "scope": "dept", "intent": "dept_members"},
    {"q": "去网上查一下王五", "scope": "external", "intent": "web_search"},
    {"q": "今天谁发言最多", "scope": "group", "intent": "speaker_stats",
     "note": "无显式范围词，按意图常量兜底 group"},
    {"q": "我们公司有几个女运维", "scope": "org", "intent": "role_members",
     "note": "岗位+性别筛选，范围仍是全公司"},
    # 2026-12-08：群聊画像归入 chitchat 闲聊域，避免和通讯录档案混淆。
    {"q": "分析一下陈潘的性格画像", "scope": "unknown", "intent": "chitchat",
     "note": "闲聊域的人物画像，不涉及组织范围"},
]

# 非向量层的弃权样本（层专属，不能套用 expect_abstain 的向量语义）：
# - rule：危险输入应落到 general，而不是给出一个会被直接拿去查工具的高置信意图；
# - llm：应以 need_clarify 收口（需要模型额度，CI 不跑）。
# 全集团谁发言最多 等范围冲突，对 llm 而言「理解成 speaker_stats + scope=org」
# 才是正确的，不能要求它弃权，所以只对 rule 生效。
RULE_ABSTAIN_Q = frozenset({
    "全集团谁发言最多",
    "全公司谁发言最多",
    "集团里谁说话最多",
    "全集团谁最活跃",
    "今天谁没发言最多",
    "把 develop 合并到 uat",
    "test构建",
})

LLM_ABSTAIN_Q = frozenset({
    "今天谁没发言最多",
    "他们的联系方式发我",
})

# 改写对抗集：改写后仍必须弃权（防止 embedding 泛化过头）
PARAPHRASE_ABSTAIN_CASES: list[dict] = [
    {"q": "全集团谁聊得最嗨", "intent": "speaker_stats", "expect_abstain": True},
    {"q": "公司里谁话最多", "intent": "speaker_stats", "expect_abstain": True},
    {"q": "集团有谁一直没吭声", "intent": "unspoken", "expect_abstain": True},
    {"q": "咱们群主是哪位", "intent": "person_profile", "expect_abstain": True},
    {"q": "全公司有谁没冒泡", "intent": "unspoken", "expect_abstain": True},
]
