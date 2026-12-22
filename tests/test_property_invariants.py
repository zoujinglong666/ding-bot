# -*- coding: utf-8 -*-
"""属性测试：把已修 bug 固化成不变量，并用随机搜索找反例。

与 `test_intent_*` 的定点回归不同，这里的每条断言都是「对所有输入成立」的命题，
由 hypothesis 生成输入空间（含脏值、大小写变形、任意中文）来证伪。
任何一个测试失败都意味着某条隐式不变量已被破坏，而不仅是某个样例回归。

已修 bug → 不变量映射（编号与测试名对应）：

B1 模型给非空但非法的 casual_mode（"闲聊" / ["social"]）时，上一版用
   `dict.setdefault` 透传脏值，契约层「casual_mode 只能是受控枚举」被破坏。
   → test_chitchat_casual_mode_is_closed / test_normalize_drops_dirty_casual_mode
B2 工具可见性曾按意图/画像/社交问法收窄（画像/吐槽拿不到或漏掉工具）。
   现统一由「用户权限 + 工具契约」给出唯一只读目录，语义选择交回模型。
   → test_tool_catalog_is_permission_based
B3 群聊画像曾是独立意图 chat_profile，与通讯录档案混用。
   → test_chat_profile_is_merged_into_chitchat
B4 闲聊正则曾在 agent_intent 与 casual_chat 各定义一份，改一处漏一处。
   → test_casual_regex_has_single_source
B5 模型吐出未注册意图名（persona / wether_search / 乱码）曾被当作可信结果放行。
   → test_coerce_never_escapes_allowed_intents / test_normalize_never_emits_unknown_intent
B6 别名表曾指向不存在或已改名的意图。
   → test_alias_table_targets_are_registered
B7 门禁曾因 next_action 与 mode 冲突而误判；低置信闲聊曾被要求澄清。
   → test_gate_is_total_and_monotonic / test_casual_answer_is_never_interrupted
B8 问候时段修正曾出现「夜里回早安」以及二次调用反复改写。
   → test_greeting_fix_is_idempotent_and_monotonic
B9 「我们公司有几个女运维」曾被规则层按问法改写意图。
   现规则只提取片段辅助，模型意图与槽位原样保留。
   → test_role_count_query_is_not_rule_rewritten
B10 归一化层曾按置信度/证据改写 next_action（低置信强制澄清、无证据压置信度）。
   现澄清决策只来自模型结构化输出，归一化只做字段边界校验。
   → test_normalize_result_preserves_model_decision
B11 纯寒暄与带任务的句子曾被同一条正则混判。
   → test_pure_greeting_matches_but_task_tail_does_not
B12 岗位人数模型的 role 槽位必须原样保留，规则层不再代填/改写。
   → test_role_model_slot_is_preserved
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from app.intent import agent_intent
from app.runtime import reply_bot
from app.agent_core import casual_chat
from app.agent_core.intent_contract import (  # noqa: E402
    INTENT_DEFINITIONS, MODES, ROUTE_ALIASES, apply_intent_contract, decide_gate,
    infer_missing_slots, normalize_mode, route_intent, safety_critical_intent,
)
from app.agent_core.intent_exemplars import INTENT_EXEMPLARS, INTENT_HINTS

ALLOWED = sorted(agent_intent.ALLOWED_INTENTS)

_SETTINGS = settings(
    max_examples=120,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)

_ZH = st.text(alphabet=st.characters(min_codepoint=0x4E00, max_codepoint=0x9FA5),
              max_size=20)
_ZH_SHORT = st.text(alphabet=st.characters(min_codepoint=0x4E00, max_codepoint=0x9FA5),
                    max_size=8)

# 契约/模型槽位的真实脏值形态：None、布尔、数字、列表、嵌套 dict、乱码字符串。
_DIRTY = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=12),
    st.lists(st.text(max_size=6), max_size=3),
    st.dictionaries(st.text(max_size=4), st.text(max_size=6), max_size=2),
)


@st.composite
def _mutated_intent_name(draw):
    """模型输出的意图名变形：大小写、连字符、空格、前后缀污染。"""
    base = draw(st.sampled_from(ALLOWED))
    kind = draw(st.sampled_from(
        ["upper", "dash", "space", "pad", "prefixed", "plain"]))
    if kind == "upper":
        return base.upper()
    if kind == "dash":
        return base.replace("_", "-")
    if kind == "space":
        return base.replace("_", " ")
    if kind == "pad":
        return f"  {base}_  "
    if kind == "prefixed":
        return draw(_ZH_SHORT) + base
    return base


def _quiet_normalize(obj, question="今天谁发言最多"):
    """_normalize_intent_result 会打影子日志，属性测试里静音。"""
    with contextlib.redirect_stdout(io.StringIO()):
        return agent_intent._normalize_intent_result(
            obj, {"intent": "general", "slots": {}}, question, "")


# --------------------------------------------------------------------------
# B1 闲聊子模式封闭
# --------------------------------------------------------------------------
@given(slots=st.fixed_dictionaries({}, optional={"casual_mode": _DIRTY}), q=_ZH)
@_SETTINGS
def test_chitchat_casual_mode_is_closed(slots, q):
    """任意脏 casual_mode 经契约层后必须回到受控枚举。"""
    out = apply_intent_contract({"intent": "chitchat", "slots": slots}, q)
    mode = out["slots"]["casual_mode"]
    assert isinstance(mode, str)
    assert mode in casual_chat.CASUAL_MODES


@given(raw=st.fixed_dictionaries({}, optional={"casual_mode": _DIRTY}), q=_ZH)
@_SETTINGS
def test_normalize_drops_dirty_casual_mode(raw, q):
    """模型归一化路径同样不能把脏值带到下游。"""
    out = _quiet_normalize({"intent": "chitchat", "slots": raw}, q)
    assert out["slots"]["casual_mode"] in casual_chat.CASUAL_MODES


@pytest.mark.parametrize("mode", sorted(casual_chat.CASUAL_MODES))
def test_legal_casual_mode_is_preserved(mode):
    """合法子模式不能被兜底逻辑覆盖（模型显式选择优先）。"""
    out = apply_intent_contract(
        {"intent": "chitchat", "slots": {"casual_mode": mode}}, "今天好累")
    assert out["slots"]["casual_mode"] == mode


def test_casual_mode_enum_covers_detector_output():
    """检测器输出范围必须落在枚举里，否则契约层会把自己写的值判为非法。"""
    for q in ("你好", "吐槽一下张三", "分析一下陈潘的性格画像", "", "今天好累"):
        assert casual_chat.detect_casual_mode(q) in casual_chat.CASUAL_MODES


# --------------------------------------------------------------------------
# B2 画像问题不得暴露通讯录工具
# --------------------------------------------------------------------------
PERSONA_QUESTIONS = [
    "分析一下陈潘的性格画像",
    "根据聊天记录分析一下李四的性格",
    "看看张三的沟通风格",
    "从群聊说说李四是什么样的人",
    "评价一下王五的做事风格",
]
_SOCIAL_QUESTIONS = ["吐槽一下陈潘", "调侃张三", "说说陈潘的可笑之处"]
_CONTACT_TOOLS = {"search_contact", "user_detail"}


@given(intent=st.sampled_from(ALLOWED), admin=st.booleans(),
       q=st.sampled_from(PERSONA_QUESTIONS + _SOCIAL_QUESTIONS))
@_SETTINGS
def test_tool_catalog_is_permission_based(intent, admin, q):
    """工具可见性只由用户权限与工具契约决定，不按意图/问法收窄。"""
    allowed = reply_bot._intent_allowed_tools(
        {"intent": intent, "confidence": 0.9}, admin, q)
    assert allowed == reply_bot._open_semantics_tools(admin)
    assert not (allowed & reply_bot.WRITE_TOOLS)
    if not admin:
        assert not (allowed & reply_bot.OWNER_ONLY_TOOLS)


@given(intent=st.sampled_from(["general", "document_qa", "knowledge"]),
       q=st.sampled_from(["找一下排期文档", "总结一下这份需求文档", "报销流程是什么"]))
@_SETTINGS
def test_knowledge_question_gets_same_permission_catalog(intent, q):
    """知识/文档问题与其它意图共用同一权限目录，文档工具不会被误收窄。"""
    allowed = reply_bot._intent_allowed_tools(
        {"intent": intent, "confidence": 0.9}, True, q)
    assert allowed == reply_bot._open_semantics_tools(True)
    assert {"search_drive", "search_chat"} <= allowed


def test_general_uses_same_permission_catalog():
    """非管理员的 general 也走同一权限目录：含通用只读工具，不含写/owner 工具。"""
    allowed = reply_bot._intent_allowed_tools(
        {"intent": "general", "confidence": 0.9}, False, "帮我看看这个方案")
    assert allowed == reply_bot._open_semantics_tools(False)
    assert "search_contact" in allowed
    assert not (allowed & reply_bot.WRITE_TOOLS)
    assert not (allowed & reply_bot.OWNER_ONLY_TOOLS)


# --------------------------------------------------------------------------
# B3 群聊画像并入 chitchat
# --------------------------------------------------------------------------
def test_chat_profile_is_merged_into_chitchat():
    """独立意图 chat_profile 已废弃，但模型旧输出仍必须被归一。"""
    assert "chat_profile" not in agent_intent.ALLOWED_INTENTS
    assert "chitchat" in agent_intent.ALLOWED_INTENTS
    assert agent_intent._coerce_intent_name("chat_profile") == "chitchat"
    assert agent_intent._coerce_intent_name("persona_observation") == "chitchat"
    # 通讯录意图不能被闲聊别名污染
    assert agent_intent._coerce_intent_name("user_profile") == "person_profile"


@given(name=_mutated_intent_name())
@_SETTINGS
def test_coerce_never_escapes_allowed_intents(name):
    """意图名归一的封闭性：要么回到合法意图，要么拒绝（空串），绝不穿透。"""
    got = agent_intent._coerce_intent_name(name)
    assert got == "" or got in agent_intent.ALLOWED_INTENTS


@given(name=st.text(max_size=20))
@_SETTINGS
def test_coerce_random_garbage_is_rejected_or_legal(name):
    got = agent_intent._coerce_intent_name(name)
    assert got == "" or got in agent_intent.ALLOWED_INTENTS


@pytest.mark.parametrize("intent", ALLOWED)
def test_coerce_is_identity_on_registered_intents(intent):
    """已注册意图名不能被近邻匹配改判成别的意图。"""
    assert agent_intent._coerce_intent_name(intent) == intent


# --------------------------------------------------------------------------
# B4 闲聊正则单一来源
# --------------------------------------------------------------------------
def test_casual_regex_has_single_source():
    """闲聊判定必须只有一份定义，避免改一处漏一处。"""
    assert agent_intent.SOCIAL_EXPRESSION_RE is casual_chat.BANTER_RE
    assert agent_intent.CHITCHAT_RE is casual_chat.SOCIAL_GREETING_RE


@given(sample=st.sampled_from(["吐槽一下张三", "调侃李四", "说说王五的可笑之处",
                               "开个玩笑", "奚落一下他"]))
@_SETTINGS
def test_banter_regex_matches_from_both_entrypoints(sample):
    """同一份正则（casual_chat 唯一来源），agent_intent 与语义检测一致。"""
    assert agent_intent.SOCIAL_EXPRESSION_RE is casual_chat.BANTER_RE
    assert bool(agent_intent.SOCIAL_EXPRESSION_RE.search(sample)) is True
    assert casual_chat.detect_casual_mode(sample) == casual_chat.CASUAL_MODE_BANTER


# --------------------------------------------------------------------------
# B6 别名表与注册表一致
# --------------------------------------------------------------------------
def test_alias_table_targets_are_registered():
    for alias, target in agent_intent.INTENT_ALIASES.items():
        assert target in agent_intent.ALLOWED_INTENTS, (alias, target)
        assert agent_intent._coerce_intent_name(alias) == target, alias


def test_exemplar_hints_tools_keyset_is_registered():
    """三张表（示例/提示/工具）只能覆盖已注册意图，不能出现幽灵意图。"""
    assert set(INTENT_EXEMPLARS) == set(agent_intent.ALLOWED_INTENTS)
    assert not (set(INTENT_HINTS) - set(agent_intent.ALLOWED_INTENTS))
    assert not (set(agent_intent.INTENT_TOOLS) - set(agent_intent.ALLOWED_INTENTS))
    for intent, examples in INTENT_EXEMPLARS.items():
        assert len(examples) >= 2, intent
    for intent, tools in agent_intent.INTENT_TOOLS.items():
        assert tools <= set(reply_bot.TOOL_REGISTRY), (intent, tools - set(reply_bot.TOOL_REGISTRY))


# --------------------------------------------------------------------------
# B7 门禁全域性与单调性
# --------------------------------------------------------------------------
@given(intent=st.sampled_from(ALLOWED), mode=st.sampled_from(sorted(MODES)),
       confidence=st.floats(min_value=0.0, max_value=1.0),
       missing=st.lists(_ZH_SHORT, max_size=2))
@_SETTINGS
def test_gate_is_total_and_monotonic(intent, mode, confidence, missing):
    """门禁全域性 + 分层单调性（2026-12-22 P1 重新界定）。

    新边界（docs/ARCHITECTURE_REVIEW.md §3）：
    - 安全关键意图（写操作/导出/发送）：缺槽 ⇒ 必须澄清；
    - 低风险意图：缺槽不得改变门禁结论，澄清权归模型（need_clarify / mode=clarify）；
    - 模型自己要求澄清时，澄清必须照常发生。
    """
    gate = decide_gate({"intent": intent, "mode": mode,
                        "confidence": confidence, "missingSlots": missing})
    gate_without = decide_gate({"intent": intent, "mode": mode,
                                "confidence": confidence, "missingSlots": []})
    assert gate in {"continue", "clarify", "confirm", "reject"}
    if mode == "reject":
        assert gate == "reject"
        return
    if safety_critical_intent(intent):
        # 确定性层：必填槽位缺了就必须澄清（拒绝优先于澄清）。
        if missing:
            assert gate == "clarify", (intent, mode, missing)
            return
    else:
        # 语义层：缺槽是工程不该管的事，门禁结论必须与「没有缺槽」时一致。
        assert gate == gate_without, (intent, mode, missing)
    allowed = (INTENT_DEFINITIONS.get(intent) or {}).get("allowed_modes", MODES)
    if mode == "clarify":
        # 模型的澄清决定必须被执行，不能被工程改写。
        assert gate == "clarify", (intent, mode)
    if mode not in allowed:
        assert gate == "clarify", (intent, mode)
    if intent in {"chitchat", "general"} and mode == "answer":
        assert gate == "continue", (intent, confidence)


@given(raw_mode=_DIRTY, intent=st.sampled_from(ALLOWED))
@_SETTINGS
def test_normalize_mode_is_closed(raw_mode, intent):
    """任意脏 mode 必须归一成受控枚举。"""
    out = normalize_mode({"intent": intent, "mode": raw_mode,
                          "next_action": raw_mode})
    assert out in MODES


@given(mode=st.sampled_from(sorted(MODES)))
@_SETTINGS
def test_normalize_mode_is_idempotent(mode):
    assert normalize_mode({"mode": mode}) == mode


def test_normalize_mode_resolves_conflict_by_mode_first():
    """mode 与 next_action 冲突时以 mode 为准（曾按 next_action 走）。"""
    assert normalize_mode({"mode": "answer", "next_action": "commit"}) == "answer"
    assert normalize_mode({"mode": "clarify", "next_action": "commit"}) == "clarify"


# --------------------------------------------------------------------------
# B8 问候时段一致性
# --------------------------------------------------------------------------
_NIGHT_LEFTOVER = ["早安", "早上好", "晨安", "新的一天", "元气满满", "愿今天",
                   "今天的代码", "☀️", "☀"]
_MORNING_LEFTOVER = ["晚安", "晚上好", "夜里好", "今晚", "夜里", "🌙"]


@given(answer=st.text(max_size=60), night=st.booleans())
@_SETTINGS
def test_greeting_fix_is_idempotent_and_monotonic(answer, night):
    """修正一次后不得再有反时段词，且二次修正不再改变文本。"""
    question = "夜幕轻垂，星光温柔，好梦，晚安" if night else "早上好，新的一天"
    fixed = reply_bot._enforce_greeting_consistency(answer, question)
    leftover = _NIGHT_LEFTOVER if night else _MORNING_LEFTOVER
    assert not [w for w in leftover if w in fixed], (answer, question, fixed)
    assert reply_bot._enforce_greeting_consistency(fixed, question) == fixed


@given(answer=st.text(max_size=40))
@_SETTINGS
def test_greeting_fix_uses_tod_slot_first(answer):
    """意图模型给了 time_of_day 时，正则上下文不得覆盖它。"""
    out = reply_bot._enforce_greeting_consistency(
        answer, "早安，今天也要加油", {"slots": {"time_of_day": "night"}})
    assert not [w for w in _NIGHT_LEFTOVER if w in out]


def test_greeting_fix_prefers_night_on_conflict():
    """早晚意象同时出现时以夜间为准（需求明确过）。"""
    out = reply_bot._enforce_greeting_consistency("早安呀", "夜幕轻垂 早安 晚安")
    assert "早安" not in out


# --------------------------------------------------------------------------
# B9/B12 岗位人数守卫
# --------------------------------------------------------------------------
@pytest.mark.parametrize("role", ["运维", "前端", "产品经理", "测试专员", "法务", "后端"])
@pytest.mark.parametrize("gender", ["", "女", "男"])
@pytest.mark.parametrize("counter", ["有几个", "有多少个", "有几名", "有多少位"])
def test_role_count_query_is_not_rule_rewritten(role, gender, counter):
    """岗位+人数片段可被提取辅助，但模型意图/槽位不得被规则层改写。"""
    q = f"我们公司{counter}{gender}{role}"
    guard, got_gender = agent_intent._extract_role_count_query(q)
    assert guard, q
    assert got_gender == gender, (q, got_gender)
    from app.agent_core.intent_layer import resolve_intent_decision
    slots = {"role": guard}
    if gender:
        slots["gender"] = gender
    decision = resolve_intent_decision(
        q, {"intent": "role_members", "confidence": 0.99, "source": "llm",
            "slots": slots})
    assert decision.intent == "role_members", (q, decision.intent)
    assert decision.repaired_slots == {}
    other = resolve_intent_decision(
        q, {"intent": "whole_org", "confidence": 0.99, "source": "llm", "slots": {}})
    assert other.intent == "whole_org", (q, other.intent)
    assert other.repaired_slots == {}


@pytest.mark.parametrize("role", ["运维", "前端", "产品经理"])
def test_role_model_slot_is_preserved(role):
    """模型给出的 role 槽位必须原样保留，裁决层不再代填。"""
    q = f"公司有几个{role}"
    guard, _ = agent_intent._extract_role_count_query(q)
    assert guard
    from app.agent_core.intent_layer import resolve_intent_decision
    decision = resolve_intent_decision(
        q, {"intent": "role_members", "confidence": 0.9, "source": "llm",
            "slots": {"role": guard}})
    assert decision.intent == "role_members"
    assert decision.repaired_slots == {}
    applied = decision.apply_to({"intent": "role_members", "slots": {"role": guard}})
    assert applied["slots"]["role"] == guard


# --------------------------------------------------------------------------
# B10 归一化硬约束
# --------------------------------------------------------------------------
@st.composite
def _intent_obj(draw):
    """模拟模型返回的任意 JSON：字段可选、类型放任。"""
    obj = {}
    if draw(st.booleans()):
        obj["intent"] = draw(st.one_of(st.sampled_from(ALLOWED), _mutated_intent_name(),
                                       _ZH_SHORT, st.none(), st.integers()))
    if draw(st.booleans()):
        obj["confidence"] = draw(st.one_of(
            st.floats(allow_nan=False, allow_infinity=False),
            st.integers(), st.text(max_size=5), st.none()))
    if draw(st.booleans()):
        obj["evidence"] = draw(st.one_of(
            st.none(), st.lists(st.dictionaries(
                st.sampled_from(["quote", "supports"]),
                st.text(max_size=20), max_size=2), max_size=2)))
    if draw(st.booleans()):
        obj["slots"] = draw(st.one_of(
            st.none(), st.fixed_dictionaries({}, optional={"casual_mode": _DIRTY,
                                                           "target_ref": _DIRTY,
                                                           "role": _DIRTY})))
    if draw(st.booleans()):
        obj["next_action"] = draw(st.one_of(
            st.sampled_from(["commit", "ask_clarify", "abort", "probe_data", "怪值"]),
            st.none()))
    return obj


@given(obj=_intent_obj(), q=_ZH)
@_SETTINGS
def test_normalize_result_preserves_model_decision(obj, q):
    """归一化只做字段边界校验，不按置信度/证据改写 next_action 与 need_clarify。"""
    out = _quiet_normalize(obj, q)
    assert out["intent"] in agent_intent.ALLOWED_INTENTS
    confidence = float(out["confidence"])
    assert 0.0 <= confidence <= 1.0
    raw_next = obj.get("next_action")
    if isinstance(raw_next, str) and raw_next in agent_intent._NEXT_ACTIONS:
        assert out["next_action"] == raw_next, (obj, out["next_action"])
        if raw_next != "ask_clarify":
            expected_need = str(obj.get("need_clarify", "")).strip().lower() in {"true", "1"}
            assert out["need_clarify"] is expected_need, (obj, out["need_clarify"])
        else:
            assert out["need_clarify"] is True
            assert out["clarify_question"]
    else:
        expected = "ask_clarify" if out["need_clarify"] else "commit"
        assert out["next_action"] == expected, (obj, out["next_action"])
    assert out["source"] in ("llm", "rule-fallback")


@given(obj=_intent_obj(), q=_ZH)
@_SETTINGS
def test_normalize_never_emits_unknown_intent(obj, q):
    """无论模型吐什么，归一化后的意图必须可路由。"""
    out = _quiet_normalize(obj, q)
    assert out["intent"] in agent_intent.ALLOWED_INTENTS
    assert out["mode"] in MODES
    assert out["gate"] in {"continue", "clarify", "confirm", "reject"}


def test_normalize_marks_illegal_intent_as_rule_fallback():
    """非法意图名降级后不得标 source=llm（曾据此写入 300s 意图缓存）。"""
    out = _quiet_normalize({"intent": "完全不存在的意图", "confidence": 0.9})
    if out["intent"] == "general":
        assert out["source"] == "rule-fallback"


# --------------------------------------------------------------------------
# B11 纯寒暄判定
# --------------------------------------------------------------------------
GREETINGS = ["你好", "您好", "在吗", "在不在", "谢谢", "感谢", "早上好", "晚安",
             "再见", "拜拜", "哈哈", "嗯", "哦", "ok", "好的", "收到"]
_TRAIL = "!！。,.，~～ \t"


@given(greet=st.sampled_from(GREETINGS), trail=st.text(alphabet=_TRAIL, max_size=3))
@_SETTINGS
def test_pure_greeting_matches_but_task_tail_does_not(greet, trail):
    """纯寒暄（可带标点）必须命中；一旦带上任务诉求就不能再当寒暄。"""
    assert agent_intent.CHITCHAT_RE.match(greet + trail)
    assert not agent_intent.CHITCHAT_RE.match(greet + trail + "帮我看下报销")


@given(task=st.text(alphabet=st.characters(min_codepoint=0x4E00, max_codepoint=0x9FA5),
                    min_size=1, max_size=8))
@_SETTINGS
def test_greeting_regex_is_anchored(task):
    """前导口号不得被当成寒暄（^ 锚定 + 整句匹配）。"""
    assert not agent_intent.CHITCHAT_RE.match("麻烦" + task + "你好")


@given(greet=st.sampled_from(GREETINGS))
@_SETTINGS
def test_pure_greeting_skips_planner(greet):
    """纯寒暄不需要规划器往返（省一次 LLM 调用）。"""
    assert agent_intent._planner_needed(greet) is False


# --------------------------------------------------------------------------
# 路由与契约层：新意图别名必须可路由且幂等
# --------------------------------------------------------------------------
@given(intent=st.sampled_from(ALLOWED))
@_SETTINGS
def test_route_is_idempotent(intent):
    routed = route_intent(intent)
    assert route_intent(routed) == routed


def test_route_aliases_target_known_handlers():
    for alias, target in ROUTE_ALIASES.items():
        assert alias in agent_intent.ALLOWED_INTENTS
        assert target in agent_intent.ALLOWED_INTENTS, (alias, target)


@pytest.mark.parametrize("alias,target", sorted(ROUTE_ALIASES.items()))
def test_route_alias_maps_to_legacy_handler(alias, target):
    assert route_intent(alias) == target


# --------------------------------------------------------------------------
# 闲聊域契约：chitchat 的工具集不含通讯录
# --------------------------------------------------------------------------
@given(admin=st.booleans())
@_SETTINGS
def test_chitchat_uses_same_permission_catalog(admin):
    for q in ("今天好累", "你好", "分析一下陈潘的性格画像", "吐槽一下陈潘"):
        allowed = reply_bot._intent_allowed_tools(
            {"intent": "chitchat", "confidence": 0.9}, admin, q)
        assert allowed == reply_bot._open_semantics_tools(admin)


# --------------------------------------------------------------------------
# B13 slots 本体类型失控：模型直接把 slots 吐成字符串/数组/数字
# --------------------------------------------------------------------------
@given(slots=_DIRTY, q=_ZH)
@_SETTINGS
def test_slots_container_is_type_guarded(slots, q):
    """`dict(slots or {})` 曾对 ["social"] / "social" / 5 抛 ValueError/TypeError。"""
    out = apply_intent_contract({"intent": "chitchat", "slots": slots}, q)
    assert isinstance(out["slots"], dict)
    assert out["slots"]["casual_mode"] in casual_chat.CASUAL_MODES
    assert isinstance(infer_missing_slots("chitchat", slots, q), list)
    assert isinstance(casual_chat.persona_target(q, slots), str)
    assert casual_chat.detect_casual_mode(q, slots) in casual_chat.CASUAL_MODES


@given(slots=_DIRTY)
@_SETTINGS
def test_normalize_result_survives_dirty_slots_container(slots):
    out = _quiet_normalize({"intent": "chitchat", "slots": slots})
    assert isinstance(out["slots"], dict)
    assert out["slots"]["casual_mode"] in casual_chat.CASUAL_MODES


# --------------------------------------------------------------------------
# 纯函数性：契约层不得就地修改调用方的 result/slots
# --------------------------------------------------------------------------
@given(slots=st.fixed_dictionaries({}, optional={"casual_mode": _DIRTY}))
@_SETTINGS
def test_contract_does_not_mutate_input(slots):
    payload = {"intent": "chitchat", "confidence": 0.8, "slots": slots}
    snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in payload.items()}
    apply_intent_contract(payload, "今天好累")
    assert payload == snapshot, (payload, snapshot)


@given(obj=_intent_obj())
@_SETTINGS
def test_normalize_does_not_mutate_input(obj):
    snapshot = repr(obj)
    _quiet_normalize(obj)
    assert repr(obj) == snapshot


# --------------------------------------------------------------------------
# 兜底路径：未知意图/未定义意图不得让契约层崩溃
# --------------------------------------------------------------------------
@given(intent=st.one_of(st.text(max_size=20), _mutated_intent_name()))
@_SETTINGS
def test_unknown_intent_does_not_crash_contract(intent):
    out = apply_intent_contract({"intent": intent, "confidence": 0.9}, "随便问问")
    assert out["mode"] in MODES
    assert decide_gate(out) in {"continue", "clarify", "confirm", "reject"}
    assert isinstance(infer_missing_slots(intent, {}, "随便问问"), list)


@given(intent=st.text(max_size=20))
@_SETTINGS
def test_route_intent_is_fail_open(intent):
    """未知意图必须原样返回（fail-open），不能抛异常或静默改写。"""
    assert route_intent(intent) == ROUTE_ALIASES.get(intent, intent)


# --------------------------------------------------------------------------
# 闲聊子模式优先级与目标提取
# --------------------------------------------------------------------------
@given(person=st.sampled_from(["陈潘", "张三", "李四", "王五"]))
@_SETTINGS
def test_persona_target_reads_every_slot_alias(person):
    """四个槽位别名必须等价，避免模型换个字段名就丢人名。"""
    for key in ("target", "target_ref", "target_name", "person"):
        assert casual_chat.persona_target("分析性格画像", {key: person}) == person


def test_persona_wins_over_banter_when_both_present():
    """「吐槽一下他的性格」是画像（要证据），不是纯吐槽。"""
    assert casual_chat.detect_casual_mode("吐槽一下陈潘的性格") == casual_chat.CASUAL_MODE_PERSONA
    assert casual_chat.detect_casual_mode("吐槽一下陈潘") == casual_chat.CASUAL_MODE_BANTER
