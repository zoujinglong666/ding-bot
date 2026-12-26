# -*- coding: utf-8 -*-
"""统一任务表示：理解、门禁、执行、渲染只消费这一种结构。

`TaskSpec` 是意图层到执行层的唯一任务契约：
- 旧字段（intent/question/object_ref/constraints/evidence_required/
  completion_condition/forbidden_actions）保持兼容；
- 拆解契约扩展 sub_questions / subtasks / plan / expected_terminal / source / goal；
- `from_decision` 负责把模型决策归一化成同一份结构：去空白、去重、过滤
  非法子问题（编造筛选词 / 只在引用块里）与空 action 的计划步骤。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.agent_core.planning.plan import step_args, step_tool


def _clean_sub_questions(raw, question: str) -> list[dict]:
    """子问题归一：去空、过滤编造/引用块、截断 120 字、按截断后文本去重。"""
    from app.agent_core.intent_contract import invents_filter, quotes_only

    out: list[dict] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        extra: dict = {}
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("question") or "").strip()
            extra = {k: v for k, v in item.items() if k not in {"text", "question"}}
        elif isinstance(item, str):
            text = item.strip()
        else:
            continue
        if not text:
            continue
        # 没有原文时不能断言「编造筛选词/只在引用块里」：那时只做结构归一，
        # 避免直接构造 IntentDecision(...).apply_to(...) 误删合法子问题。
        if question and (invents_filter(text, question) or quotes_only(text, question)):
            continue
        text = text[:120]
        if text in seen:
            continue
        seen.add(text)
        entry = dict(extra)
        entry["text"] = text
        out.append(entry)
    return out


def _clean_subtasks(raw) -> list[str]:
    """子任务归一：截断 240 字后去重，最多保留 6 条（与多任务执行器上限一致）。"""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, str):
            continue
        text = item.strip()[:240]
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= 6:
            break
    return out


def _clean_plan(raw) -> list[dict]:
    """计划步骤归一，与 planning.plan 共享 tool/input.tool/args 解析口径。

    - 同时接受模型旧格式（action + input.tool）与新格式（tool + args）；
    - 保留原始 1-based 步骤号，不因过滤非法步骤重编号（`$N` 引用必须与执行层一致）；
    - 相同 tool+args（或仅 action 且 input 相同）的重复步骤只保留第一次出现。
    """
    out: list[dict] = []
    seen: set[tuple] = set()
    for index, item in enumerate(raw if isinstance(raw, list) else [], 1):
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "").strip()[:40]
        tool = step_tool(item)
        if not action and not tool:
            continue
        args = step_args(item)
        if tool:
            try:
                key = ("tool", tool, json.dumps(args, ensure_ascii=False,
                                                sort_keys=True, default=str))
            except (TypeError, ValueError):
                key = ("tool", tool, str(args))
        else:
            inp = item.get("input") if isinstance(item.get("input"), dict) else {}
            try:
                key = ("action", action, json.dumps(inp, ensure_ascii=False,
                                                    sort_keys=True, default=str))
            except (TypeError, ValueError):
                key = ("action", action, str(inp))
        if key in seen:
            continue
        seen.add(key)
        step = dict(item)
        step["step"] = index
        step["action"] = action
        step["purpose"] = str(item.get("purpose") or "").strip()[:80]
        inp = item.get("input") if isinstance(item.get("input"), dict) else {}
        if not inp and tool:
            inp = {"tool": tool, **args}
        step["input"] = dict(inp)
        if tool:
            step["tool"] = tool
        if args:
            step["args"] = dict(args)
        out.append(step)
    return out


@dataclass
class TaskSpec:
    intent: str
    question: str = ""
    object_ref: dict | None = None
    constraints: dict = field(default_factory=dict)
    evidence_required: list[str] = field(default_factory=list)
    completion_condition: str = ""
    forbidden_actions: list[str] = field(default_factory=list)
    # 统一拆解契约（P1）：子问题、子任务、意图计划、终态与来源
    sub_questions: list[dict] = field(default_factory=list)
    subtasks: list[str] = field(default_factory=list)
    plan: list[dict] = field(default_factory=list)
    expected_terminal: str = ""
    source: str = ""
    goal: str = ""

    @classmethod
    def from_decision(cls, decision: dict | None, question: str = "") -> "TaskSpec":
        """从意图决策 dict 构造唯一任务契约（不修改原 decision）。"""
        data = decision if isinstance(decision, dict) else {}
        slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
        q = str(question or data.get("question") or "")
        raw_subs = data.get("sub_questions")
        raw_tasks = slots.get("subtasks")
        if not isinstance(raw_tasks, list):
            raw_tasks = data.get("subtasks")
        evidence = [
            str(x).strip() for x in (data.get("evidence_required") or [])
            if str(x or "").strip()
        ] if isinstance(data.get("evidence_required"), list) else []
        forbidden = [
            str(x).strip() for x in (data.get("forbidden_actions") or [])
            if str(x or "").strip()
        ] if isinstance(data.get("forbidden_actions"), list) else []
        obj = data.get("object_ref") if isinstance(data.get("object_ref"), dict) else None
        constraints = data.get("constraints") if isinstance(data.get("constraints"), dict) else {}
        return cls(
            intent=str(data.get("intent") or "").strip(),
            question=q,
            object_ref=dict(obj) if obj else None,
            constraints=dict(constraints),
            evidence_required=evidence,
            completion_condition=str(data.get("completion_condition") or "").strip(),
            forbidden_actions=forbidden,
            sub_questions=_clean_sub_questions(raw_subs, q),
            subtasks=_clean_subtasks(raw_tasks),
            plan=_clean_plan(data.get("plan")),
            expected_terminal=str(data.get("expected_terminal") or "").strip(),
            source=str(data.get("source") or "").strip(),
            goal=str(data.get("goal") or "").strip(),
        )

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "question": self.question,
            "object_ref": dict(self.object_ref or {}),
            "constraints": dict(self.constraints),
            "evidence_required": list(self.evidence_required),
            "completion_condition": self.completion_condition,
            "forbidden_actions": list(self.forbidden_actions),
            "sub_questions": [dict(s) for s in self.sub_questions],
            "subtasks": list(self.subtasks),
            "plan": [dict(p) for p in self.plan],
            "expected_terminal": self.expected_terminal,
            "source": self.source,
            "goal": self.goal,
        }
