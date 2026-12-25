# -*- coding: utf-8 -*-
"""关键词片段抽取的召回与完整性验证。

背景（2026-12-08）：规则层过去用整句正则判断，复合查询（部门 × 岗位 × 性别 ×
询问形态）要么全不命中，要么把「女运维」整体当岗位名。现在改为先切片段再映射：

    「我们部门的女运维有那几个」
      → dept=我们部门(self) / gender=女 / role=运维 / ask=both

本文件验证两件事：
1. 完整性：每一类条件都被切出来，不丢片段；
2. 准确性：片段不串位（性别不进 role、岗位不进 dept），且不凭空新增条件。
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intent import agent_intent  # noqa: E402
from app.agent_core.query_fragments import (  # noqa: E402
    extract_fragments, merge_into_slots,
)


def frag_of(q: str):
    return extract_fragments(q)


class TestSingleFragments:
    """单条件与复合条件的精确切分。"""

    @pytest.mark.parametrize("q,dept,is_self", [
        ("运维组有哪几个", "运维组", False),
        ("数据信息中心有多少人", "数据信息中心", False),
        ("我们部门有几个人", "我们部门", True),
        ("本组有几个女生", "本组", True),
        ("有几个女运维", "", False),
    ])
    def test_department(self, q, dept, is_self):
        f = frag_of(q)
        assert f.dept == dept, (q, f.dept)
        assert f.dept_is_self is is_self, (q, f.dept_is_self)

    @pytest.mark.parametrize("q,role,gender", [
        ("我们部门的女运维有那几个", "运维", "女"),
        ("我们部门有几个女运维", "运维", "女"),
        ("数据信息中心的男产品经理有多少位", "产品经理", "男"),
        ("前端组的高级前端工程师都有谁", "高级前端工程师", ""),
        ("运维组有那几位", "", ""),
    ])
    def test_role_and_gender(self, q, role, gender):
        f = frag_of(q)
        assert f.role == role, (q, f.role)
        assert f.gender == gender, (q, f.gender)

    @pytest.mark.parametrize("q,shape", [
        ("我们部门的女运维有那几个", "both"),
        ("我们部门有几个女运维", "count"),
        ("数据信息中心的男产品经理有多少位", "count"),
        ("前端组的高级前端工程师都有谁", "list"),
        # 「有那几位」既是问名单也隐含人数，按 both 处理（与「有哪几个」一致）
        ("运维组有那几位", "both"),
        ("运维组人数", "count"),
    ])
    def test_ask_shape(self, q, shape):
        assert frag_of(q).ask_shape == shape, q

    def test_fragments_keep_original_order(self):
        f = frag_of("我们部门的女运维有那几个")
        assert f.fragments == ("我们部门", "女", "运维", "那几个"), f.fragments


class TestNoFalsePositives:
    """片段不得凭空出现，也不能把正常词切坏。"""

    @pytest.mark.parametrize("q,key,value", [
        ("部门经理有几个", "role", "部门经理"),      # 不能被剥成「经理」
        ("子女教育补贴怎么申请", "gender", ""),        # 「子女」不是女
        ("运维组的排期文档发我一下", "gender", ""),
        ("今天谁请假了", "role", ""),
        ("这个方案有什么风险", "dept", ""),
    ])
    def test_no_bogus_fragment(self, q, key, value):
        f = frag_of(q)
        actual = getattr(f, key)
        assert actual == value, (q, key, actual)

    def test_document_query_does_not_get_people_slots(self):
        out = agent_intent.classify_intent("运维组的排期文档发我一下")
        # 文档需求已交给模型识别，规则层最多落到 general；
        # 关键是不得以局部岗位词把它抢成 role/dept_members。
        assert out["intent"] in ("general", "document_qa")
        assert "dept" not in out["slots"], out["slots"]
        assert "role" not in out["slots"], out["slots"]


DEPTS = [("", "", False), ("我们部门的", "我们部门", True),
         ("运维组的", "运维组", False), ("数据信息中心的", "数据信息中心", False)]
GENDERS = ["", "女", "男"]
ROLES = ["运维", "产品经理", "前端工程师"]
ASKS = [("有几个", "count"), ("有哪几个", "both"),
        ("都有谁", "list"), ("有多少位", "count")]

_MATRIX = list(itertools.product(DEPTS, GENDERS, ROLES, ASKS))


class TestCombinationMatrix:
    """多条件组合：144 种句式全量验证召回率与准确性。"""

    @pytest.mark.parametrize("dept_phrase,dept,is_self,gender,role,ask,shape",
                             [(d[0], d[1], d[2], g, r, a[0], a[1])
                              for d, g, r, a in _MATRIX])
    def test_combination(self, dept_phrase, dept, is_self, gender, role, ask, shape):
        q = f"{dept_phrase}{gender}{role}{ask}"
        f = frag_of(q)
        assert f.dept == dept, (q, f.dept)
        assert f.dept_is_self is is_self, (q, f.dept_is_self)
        assert f.gender == gender, (q, f.gender)
        assert f.role == role, (q, f.role)
        assert f.ask_shape == shape, (q, f.ask_shape)

    def test_recall_and_precision_report(self):
        """汇总统计：召回率与准确率都必须 100%，否则打印失配样例。"""
        total = hits = 0
        misses = []
        for d, g, r, a in _MATRIX:
            q = f"{d[0]}{g}{r}{a[0]}"
            f = frag_of(q)
            total += 1
            ok = (f.dept == d[1] and f.dept_is_self is d[2]
                  and f.gender == g and f.role == r and f.ask_shape == a[1])
            if ok:
                hits += 1
            else:
                misses.append((q, f.as_dict()))
        recall = hits / total
        print(f"[FRAGMENTS] 组合召回 {hits}/{total} = {recall:.1%}")
        assert recall == 1.0, misses[:3]


class TestClassifyMapping:
    """片段必须真的落到 slots 上，而不只是切出来。"""

    def test_composite_query_maps_all_conditions(self):
        out = agent_intent.classify_intent("我们部门的女运维有那几个")
        assert out["intent"] == "role_members"
        assert out["slots"]["dept"] == "我们部门"
        assert out["slots"]["gender"] == "女"
        assert out["slots"]["role"] == "运维"
        assert out["slots"]["answer_shape"] == "list"

    def test_count_before_role(self):
        out = agent_intent.classify_intent("我们部门有几个女运维")
        assert out["intent"] == "role_members"
        assert out["slots"]["role"] == "运维"
        assert out["slots"]["answer_shape"] == "count"

    def test_named_dept_composite(self):
        out = agent_intent.classify_intent("数据信息中心的男产品经理有多少位")
        assert out["intent"] == "role_members"
        assert out["slots"]["dept"] == "数据信息中心"
        assert out["slots"]["role"] == "产品经理"
        assert out["slots"]["gender"] == "男"

    def test_dept_only_query_stays_dept_members(self):
        out = agent_intent.classify_intent("运维组有那几位")
        assert out["intent"] == "dept_members"
        assert out["slots"]["dept"] == "运维组"

    def test_merge_does_not_override_real_dept(self):
        slots = {"dept": "运维组", "role": "运维"}
        merged = merge_into_slots(slots, frag_of("我们部门的女运维有那几个"),
                                  "role_members")
        assert merged["dept"] == "运维组"      # 具体部门名优先于片段里的代词
        assert merged["role"] == "运维"
        assert merged["gender"] == "女"

    def test_dirty_gender_role_is_corrected(self):
        # 旧规则会把「女运维」整体写进 role；片段层负责纠正
        slots = {"role": "女运维"}
        merged = merge_into_slots(slots, frag_of("我们部门的女运维有那几个"),
                                  "role_members")
        assert merged["role"] == "运维"
        assert merged["gender"] == "女"

    def test_non_people_intent_ignores_fragments(self):
        slots = {}
        merge_into_slots(slots, frag_of("运维组的女运维有几个"), "knowledge")
        assert slots == {}


class TestModelPathIgnoresRuleFragments:
    """规则片段只做降级兜底：不注入模型 prompt，也不回填模型漏掉的语义槽位。"""

    def test_prompt_has_no_rule_fragments(self):
        import asyncio
        from unittest.mock import patch

        from app.runtime import reply_bot

        captured: dict = {}

        async def fake_text(*args, **kwargs):
            captured["user"] = kwargs.get("user") or (args[2] if len(args) > 2 else "")
            return ('{"intent":"role_members","confidence":0.9,'
                    '"slots":{"dept":"我们部门","role":"运维","gender":"女"},'
                    '"evidence":[{"quote":"我们部门的女运维有那几个","supports":"原文"}]}')

        with patch.object(reply_bot, "_langchain_text", fake_text), \
                patch.object(reply_bot, "CACHE", {}), \
                patch.object(reply_bot, "_model_blocked", lambda chat_id: False):
            asyncio.run(reply_bot.classify_intent_llm(
                "我们部门的女运维有那几个", "张三", "u1", None, "", "c1"))

        user = captured.get("user") or ""
        assert "规则层关键词片段" not in user
        assert "我们部门的女运维有那几个" in user

    def test_model_missing_semantic_slots_not_backfilled_by_rules(self):
        from app.intent import agent_intent

        obj = {"intent": "role_members", "confidence": 0.9,
               "slots": {"role": "运维"}}
        fallback = agent_intent.classify_intent("我们部门的女运维有那几个")
        out = agent_intent._normalize_intent_result(
            obj, fallback, "我们部门的女运维有那几个", "")
        slots = out.get("slots") or {}
        assert slots.get("role") == "运维"
        assert "gender" not in slots
        assert "answer_shape" not in slots

    def test_content_semantics_target_reads_model_slots_not_rule_wordlist(self):
        from app.agent_core.content_semantics import analyze_content

        decision = {"intent": "role_members",
                    "slots": {"role": "运维", "gender": "女"}}
        sem = analyze_content("我们部门的女运维有哪几个", intent_decision=decision)
        assert sem.target == "运维"
        # 无模型决策时不靠词表猜角色（“运维”不在目标里）
        plain = analyze_content("我们部门的女运维有哪几个")
        assert plain.target == ""
