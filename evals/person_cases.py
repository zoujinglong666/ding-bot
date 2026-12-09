# -*- coding: utf-8 -*-
"""人簇标注集（person_* / role / dept / executives / leader / relationship / self / contact）。

为什么单独成集：
- 向量路由层只负责 6 个只读安全意图，人簇不在其职责内；
  把人簇混进 GOLD_CASES 会让向量层"看起来"大量弃权，掩盖真实表现。
- 规则层与 LLM 层才是人簇的主责，本集只喂给这两层评测。

来源说明：本文件是**离线构造的标注集**（覆盖真实话术结构），用于在拿到
生产日志前先建立人簇基线。它不是生产日志真值，禁止作为灰度验收结论。
真实数据接入流程见 evals/promote_labels.py：mine → 人工复核 → promote。
"""
from __future__ import annotations

PERSON_CASES: list[dict] = [
    # ---- person_profile：某个人的档案/职位/部门/身份 ----
    {"q": "张三是什么职位", "intent": "person_profile"},
    {"q": "李四的部门是哪个", "intent": "person_profile"},
    {"q": "王五是谁", "intent": "person_profile"},
    {"q": "赵六是什么人", "intent": "person_profile"},
    {"q": "陈七是干什么的", "intent": "person_profile"},
    {"q": "刘八在哪个部门", "intent": "person_profile"},
    {"q": "周九什么职位", "intent": "person_profile"},
    {"q": "吴十是不是老板", "intent": "person_profile"},
    {"q": "郑一是不是领导", "intent": "person_profile"},
    {"q": "孙二是不是高管", "intent": "person_profile"},
    {"q": "张三是不是主管", "intent": "person_profile"},
    {"q": "李四是负责人吗", "intent": "person_profile"},

    # ---- role_members：按岗位/职位查人（不是查某个人） ----
    {"q": "行政主管是谁", "intent": "role_members"},
    {"q": "谁是HRBP", "intent": "role_members"},
    {"q": "有哪些前端工程师", "intent": "role_members"},
    {"q": "公司的财务经理是谁", "intent": "role_members"},
    {"q": "有谁是测试工程师", "intent": "role_members"},
    {"q": "产品经理有哪几位", "intent": "role_members"},
    {"q": "谁是法务专员", "intent": "role_members"},
    {"q": "招聘主管是谁", "intent": "role_members"},
    {"q": "谁在做运维", "intent": "role_members"},
    {"q": "有哪几个UI设计师", "intent": "role_members"},
    {"q": "谁是数据分析师", "intent": "role_members"},
    {"q": "后端负责人是哪位", "intent": "role_members"},

    # ---- dept_members：某个部门有哪些人 ----
    {"q": "研发中心有哪些人", "intent": "dept_members"},
    {"q": "市场部有多少人", "intent": "dept_members"},
    {"q": "人力资源部的成员", "intent": "dept_members"},
    {"q": "财务部的人有哪些", "intent": "dept_members"},
    {"q": "前端组有谁", "intent": "dept_members"},
    {"q": "运维中心都有谁", "intent": "dept_members"},
    {"q": "销售部有多少个人", "intent": "dept_members"},
    {"q": "产品中心的人员", "intent": "dept_members"},
    {"q": "测试组有哪些成员", "intent": "dept_members"},
    {"q": "法务部有几个人", "intent": "dept_members"},
    {"q": "设计部都有哪些人", "intent": "dept_members"},
    {"q": "采购部成员名单", "intent": "dept_members"},

    # ---- executives：高管/管理层职位集合 ----
    {"q": "高管有哪些", "intent": "executives"},
    {"q": "管理层都有谁", "intent": "executives"},
    {"q": "领导班子成员", "intent": "executives"},
    {"q": "高层有哪几位", "intent": "executives"},
    {"q": "谁是公司高管", "intent": "executives"},
    {"q": "决策层都是谁", "intent": "executives"},
    {"q": "集团高管名单", "intent": "executives"},
    {"q": "有哪些高层领导", "intent": "executives"},
    {"q": "公司领导都有谁", "intent": "executives"},
    {"q": "管理层名单", "intent": "executives"},
    {"q": "高管团队有哪些人", "intent": "executives"},
    {"q": "谁是高层", "intent": "executives"},

    # ---- leader：汇报线 ----
    {"q": "我的主管是谁", "intent": "leader"},
    {"q": "张三的直属上级是谁", "intent": "leader"},
    {"q": "李四的领导是谁", "intent": "leader"},
    {"q": "王五的老板是谁", "intent": "leader"},
    {"q": "我的上级是谁", "intent": "leader"},
    {"q": "赵六的部门负责人是谁", "intent": "leader"},
    {"q": "查一下陈七的主管", "intent": "leader"},
    {"q": "刘八的汇报线", "intent": "leader"},
    {"q": "我的部门负责人是谁", "intent": "leader"},
    {"q": "周九上司是谁", "intent": "leader"},
    {"q": "我的领导是谁", "intent": "leader"},
    {"q": "吴十的上级是哪位", "intent": "leader"},

    # ---- relationship：两人是否上下级 ----
    {"q": "王五是不是我的上级", "intent": "relationship"},
    {"q": "我是不是张三的上级", "intent": "relationship"},
    {"q": "李四是不是我的主管", "intent": "relationship"},
    {"q": "我是不是李四的领导", "intent": "relationship"},
    {"q": "赵六是不是王五的上司", "intent": "relationship"},
    {"q": "张三算不算我的老板", "intent": "relationship"},
    {"q": "王五是不是我的领导", "intent": "relationship"},
    {"q": "我是不是陈七的上级", "intent": "relationship"},
    {"q": "刘八是不是我的老板", "intent": "relationship"},
    {"q": "周九是不是我的主管", "intent": "relationship"},
    {"q": "我是不是吴十的上级", "intent": "relationship"},
    {"q": "郑一是不是我的上级", "intent": "relationship"},

    # ---- self_attribute：提问者自己的档案属性 ----
    {"q": "我的部门是什么", "intent": "self_attribute"},
    {"q": "我在哪个部门", "intent": "self_attribute"},
    {"q": "我的工号是多少", "intent": "self_attribute"},
    {"q": "我的职位是什么", "intent": "self_attribute"},
    {"q": "我的岗位是什么", "intent": "self_attribute"},
    {"q": "我是哪个部门的", "intent": "self_attribute"},
    {"q": "我的角色是什么", "intent": "self_attribute"},
    {"q": "我的身份是哪个", "intent": "self_attribute"},
    {"q": "我本人的部门", "intent": "self_attribute"},
    {"q": "我所在部门是哪个", "intent": "self_attribute"},
    {"q": "我的职级是什么", "intent": "self_attribute"},
    {"q": "我的汇报线是什么", "intent": "leader"},

    # ---- contact_info：联系方式 ----
    {"q": "张三的联系方式发我", "intent": "contact_info"},
    {"q": "李四的手机号", "intent": "contact_info"},
    {"q": "王五的邮箱", "intent": "contact_info"},
    {"q": "赵六的电话是多少", "intent": "contact_info"},
    {"q": "他们的联系方式发我", "intent": "contact_info"},
    {"q": "刚才那几位同事的邮箱", "intent": "contact_info"},
    {"q": "陈七的手机号是多少", "intent": "contact_info"},
    {"q": "刘八手机号发我", "intent": "contact_info"},
    {"q": "高管的联系电话", "intent": "contact_info"},
    {"q": "上面提到的同事联系方式", "intent": "contact_info"},
    {"q": "周九的电话", "intent": "contact_info"},
    {"q": "吴十的邮箱是什么", "intent": "contact_info"},

    # ---- 生产日志 badcase（2026-12-07）----
    # 「我们公司有几个女运维」曾被答成「全集团 710 人」的部门明细：
    # 岗位 + 性别 + 人数 被「我们公司」带偏成 whole_org。
    {"q": "我们公司有几个女运维", "intent": "role_members"},
    {"q": "公司有多少个女产品经理", "intent": "role_members"},
    # 2026-12-08：群聊画像归入 chitchat 闲聊域，不再与通讯录档案共用标签。
    # 原因：该基于群聊发言做画像，不是查档案。
    {"q": "分析一下陈潘的性格画像", "intent": "chitchat"},
    {"q": "根据聊天记录分析一下李四的性格", "intent": "chitchat"},
]
