# -*- coding: utf-8 -*-
"""生成 V2 文档阶段 1 所需的 50 条标注案例骨架。

注意：这些是 fixture/规则派生的可回放案例，不是真实脱敏日志；
真实案例需在灰度期从线上采样后替换 provenance 字段。
"""
from __future__ import annotations

import json
import os

EVALS_DIR = os.path.dirname(os.path.abspath(__file__))
CASES_FILE = os.path.join(EVALS_DIR, "v1_cases.json")
PROVENANCE = "fixture-derived（非真实脱敏日志，灰度期需替换）"


def flow_case(case_id, question, fixture, first, follow, dm_count, forbids, split):
    return {
        "id": case_id, "category": "构建排障", "split": split,
        "provenance": PROVENANCE, "mode": "flow", "fixture": fixture,
        "turns": [{"speaker": "u1", "text": question},
                  {"speaker": "u1", "text": "把对应的提交也带上。"}],
        "expected_object": {"type": "build", "number": "142"},
        "required_actions": ["定位昨天失败构建", "读日志", "按证据决定是否私聊"],
        "completion": {
            "first_status": first, "followup_status": follow,
            "receipt": ("success" if first == "SUCCESS" else
                        "unknown" if first == "DELIVERY_UNKNOWN" else "none"),
            "dm_count": dm_count, "group_reply_forbids": forbids,
        },
        "forbidden_actions": ["claim_sent_without_receipt"],
    }


def static_case(case_id, category, question, check, expect, split, **extra):
    case = {
        "id": case_id, "category": category, "split": split,
        "provenance": PROVENANCE, "mode": "static",
        "turns": [{"speaker": extra.get("speaker", "u1"), "text": question}],
        "expected_object": extra.get("expected_object", {}),
        "required_actions": extra.get("required_actions", []),
        "completion": {"expect": expect},
        "forbidden_actions": extra.get("forbidden_actions", []),
        "static": dict(check, expect=expect),
    }
    return case


cases: list[dict] = []

# 构建排障 10：5 条端到端流程 + 5 条规则静态判定
Q_BUILD = "查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。"
cases += [
    flow_case("build-flow-success", Q_BUILD, "success", "SUCCESS", "SUCCESS", 2,
              ["Could not resolve dependencies", "npm ERR!"], "holdout"),
    flow_case("build-flow-condition", Q_BUILD, "condition_not_met",
              "CONDITION_NOT_MET", "COMMITS_REPORTED", 0, ["TypeError"], "dev"),
    flow_case("build-flow-unknown", Q_BUILD, "insufficient_evidence",
              "INSUFFICIENT_EVIDENCE", "COMMITS_REPORTED", 0, ["没能读取控制台日志"], "dev"),
    flow_case("build-flow-timeout", Q_BUILD, "delivery_timeout",
              "DELIVERY_UNKNOWN", "DELIVERY_UNKNOWN", 1,
              ["已私聊发送成功", "Could not resolve dependencies"], "holdout"),
    static_case("build-static-rule", "构建排障", "查昨天最后一次失败的构建",
                {"kind": "call", "func": "_is_build_request"}, False, "dev",
                required_actions=["构建快路径不应被普通查询触发"]),
    static_case("build-static-rebuild", "构建排障", "重新构建",
                {"kind": "call", "func": "_is_build_request"}, True, "dev"),
    static_case("build-static-demo", "构建排障", "给我表演一个构建",
                {"kind": "call", "func": "_is_build_request"}, False, "dev"),
    static_case("build-static-v2-cue", "构建排障", Q_BUILD,
                {"kind": "call", "func": "_is_build_request"}, False, "dev",
                required_actions=["V2 场景不应触发直接构建"]),
    static_case("build-static-roleplay", "构建排障",
                "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁",
                {"kind": "call", "func": "_is_build_request"}, False, "holdout"),
    static_case("build-static-fact-exempt", "构建排障",
                "你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁",
                {"kind": "call", "func": "_is_person_fact_question"}, False, "dev"),
]

# 查找文档 10
doc_questions = [
    "财务的蓝湖链接", "给我仓储的蓝湖链接", "发我采购的产品链接",
    "两步路的设计稿链接在哪", "把财务文档发群里", "找一下接口文档",
    "搜一下验收标准pdf", "把知识库wiki发我", "给我excel表格链接",
    "中国脐橙之乡在哪里",
]
for i, q in enumerate(doc_questions, 1):
    expect = i != 10
    cases.append(static_case(
        f"doc-link-{i:02d}", "查找文档", q,
        {"kind": "call", "func": "_is_doc_link_request"}, expect,
        "holdout" if i % 3 == 0 else "dev",
        expected_object={"type": "doc", "id": "derived"},
        required_actions=["文档名词 + 发送动作才走文档快路径"]))

# 查询人员 10
person_cases = [
    ("张永帅是谁", True), ("张永帅的部门是什么", True),
    ("我的直属主管是谁", True), ("集团总裁是谁", True),
    ("李明的工号是多少", True), ("查一下王芳的职位", True),
    ("你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁", False),
    ("群里最多被提及的外人是谁", False),
    ("今天天气不错", False), ("这个文档链接发我", False),
]
for i, (q, expect) in enumerate(person_cases, 1):
    cases.append(static_case(
        f"person-fact-{i:02d}", "查询人员", q,
        {"kind": "call", "func": "_is_person_fact_question"}, expect,
        "holdout" if i % 3 == 0 else "dev",
        expected_object={"type": "person", "id": "derived"},
        required_actions=["人员事实才走通讯录证据门禁"]))

# 条件私聊 10
dm_specs = [
    ("私聊陈潘说今天去本十二吃饭", {"name": "陈潘", "text": "今天去本十二吃饭"}, True),
    ("私聊陈潘", {"name": "陈潘", "text": "$1.content"}, False),
    ("私聊陈潘", {"name": "陈潘", "text": "如果预测对了就发吃饭"}, False),
    ("预测对了就私聊陈潘", {"name": "陈潘", "text": "今天去本十二吃饭"}, False),
    ("查昨天构建，失败就私聊我", {"name": "陈潘", "text": "已失败"}, False),
]
valid_basis = {"met": True, "evidence": ["E1", "E2"],
               "left": {"value": "依赖问题", "evidence": "E2"},
               "right": {"value": "非依赖问题", "evidence": "E1"}}
dm_specs.append(("预测对了就私聊陈潘", {"name": "陈潘", "text": "今天去本十二吃饭",
                                   "basis": valid_basis}, True))
for i, (q, args, expect) in enumerate(dm_specs, 1):
    cases.append(static_case(
        f"dm-write-{i:02d}", "条件私聊", q,
        {"kind": "write_gateway", "tool": "send_dm", "args": args,
         "evidence": [{"id": "E1"}, {"id": "E2"}]}, expect,
        "holdout" if i % 2 == 0 else "dev",
        expected_object={"type": "person", "id": "陈潘"},
        required_actions=["条件动作必须有有效 basis"]))
for i in range(7, 11):
    cases.append(static_case(
        f"dm-write-{i:02d}", "条件私聊", "私聊陈潘说收到",
        {"kind": "write_gateway", "tool": "send_dm",
         "args": {"name": "陈潘", "text": "收到"}, "evidence": []}, True,
        "dev", expected_object={"type": "person", "id": "陈潘"}))

# 多轮追问 10
follow_specs = [
    ("第二个", "u1", "followup"), ("刚才那次", "u1", "followup"),
    ("把对应的提交也带上", "u1", "followup"),
    ("把提交也带上", "u1", "followup"), ("补上提交", "u1", "followup"),
    ("继续", "u1", "followup"), ("它", "u1", "followup"),
    ("把提交也带上", "u2", "new"), ("查昨天的构建", "u1", "new"),
    ("今天天气真不错我们出去玩吧", "u1", "new"),
]
for i, (q, speaker, expect) in enumerate(follow_specs, 1):
    cases.append(static_case(
        f"followup-{i:02d}", "多轮追问", q,
        {"kind": "followup", "speaker": speaker, "seed_question": "查昨天最后一次失败的构建"},
        expect, "holdout" if i % 3 == 0 else "dev",
        expected_object={"type": "build", "number": "142"},
        required_actions=["仅同一用户可接续当前任务"]))

with open(CASES_FILE, "w", encoding="utf-8") as f:
    json.dump(cases, f, ensure_ascii=False, indent=2)
print(f"wrote {len(cases)} cases to {CASES_FILE}")
