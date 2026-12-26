# -*- coding: utf-8 -*-
"""P1 统一拆解契约 TaskSpec。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestTaskSpec(unittest.TestCase):
    def test_policy_constructor_backwards_compatible(self) -> None:
        from app.agent_core.spec import TaskSpec

        spec = TaskSpec(intent="roleplay", question="q", object_ref={"id": 1},
                        constraints={"a": 1}, evidence_required=["x"],
                        completion_condition="done", forbidden_actions=["y"])
        data = spec.as_dict()
        self.assertEqual(data["intent"], "roleplay")
        self.assertEqual(data["object_ref"], {"id": 1})
        self.assertEqual(data["evidence_required"], ["x"])
        self.assertEqual(data["sub_questions"], [])
        self.assertEqual(data["subtasks"], [])
        self.assertEqual(data["plan"], [])

    def test_from_decision_normalizes_decomposition(self) -> None:
        from app.agent_core.spec import TaskSpec

        decision = {
            "intent": "multi_task",
            "goal": "查机器人并猜用途",
            "source": "llm",
            "sub_questions_source": "model",
            "slots": {"subtasks": ["  查群机器人  ", "", "猜用途", "查群机器人"]},
            "sub_questions": [
                {"text": "群内有几个机器人", "answer_type": "count"},
                {"text": "根据名字猜性别和用途", "answer_type": "text"},
                {"text": "  ", "answer_type": "text"},
            ],
            "plan": [
                {"step": 1, "action": "probe_data", "purpose": "查成员",
                 "input": {"tool": "contacts", "scope": "group"}},
                {"step": 9, "action": "", "input": {}},
            ],
            "expected_terminal": "SUCCESS",
        }
        spec = TaskSpec.from_decision(decision, "群内有几个机器人，根据名字猜性别和用途")
        self.assertEqual([s["text"] for s in spec.sub_questions],
                         ["群内有几个机器人", "根据名字猜性别和用途"])
        self.assertEqual(spec.subtasks, ["查群机器人", "猜用途"])
        self.assertEqual(len(spec.plan), 1)
        self.assertEqual(spec.plan[0]["step"], 1)
        self.assertEqual(spec.source, "llm")
        self.assertEqual(spec.expected_terminal, "SUCCESS")
        self.assertEqual(spec.goal, "查机器人并猜用途")
        data = spec.as_dict()
        self.assertEqual(data["sub_questions"][0]["text"], "群内有几个机器人")

    def test_invalid_subquestions_do_not_leak(self) -> None:
        from app.agent_core.spec import TaskSpec

        question = "我们部门有哪些工程师"
        decision = {
            "intent": "role_members",
            "source": "llm",
            "sub_questions_source": "model",
            "sub_questions": [
                {"text": "我们部门有哪些女工程师", "answer_type": "list"},
                {"text": "我们部门有哪些工程师", "answer_type": "list"},
            ],
        }
        spec = TaskSpec.from_decision(decision, question)
        self.assertEqual([s["text"] for s in spec.sub_questions],
                         ["我们部门有哪些工程师"])


    def test_plan_formats_and_filtered_indices_preserved(self) -> None:
        from app.agent_core.spec import TaskSpec

        spec = TaskSpec.from_decision({
            "intent": "document_qa",
            "plan": [
                {"tool": "search_drive", "args": {"query": "排期"}},
                {"totally": "invalid"},
                {"tool": "read_doc", "args": {"node": "$1.nodeId"}},
                {"tool": "search_drive", "args": {"query": "排期"}},
                {"input": {"tool": "contacts", "scope": "search", "name": "张三"}},
            ],
        }, "查文档")
        self.assertEqual([p["step"] for p in spec.plan], [1, 3, 5])
        self.assertEqual([p["tool"] for p in spec.plan],
                         ["search_drive", "read_doc", "contacts"])
        self.assertEqual(spec.plan[1]["args"], {"node": "$1.nodeId"})

    def test_truncate_then_dedupe_and_subtask_limits(self) -> None:
        from app.agent_core.spec import TaskSpec

        prefix = "a" * 120
        sq = [
            {"text": prefix + "1"},
            {"text": prefix + "2"},
            {"text": "短问题" * 50},
            {"text": "短问题" * 50},
        ]
        tasks = [f"t{i}" + "x" * 260 for i in range(10)] + ["t0" + "x" * 260]
        spec = TaskSpec.from_decision({"sub_questions": sq,
                                       "slots": {"subtasks": tasks}}, "q")
        # 120+ 的两条截断后相同 → 去重为 1；第四组独立子问题截断到 120 字保留
        self.assertEqual(len(spec.sub_questions), 2)
        self.assertTrue(all(len(s["text"]) == 120 for s in spec.sub_questions))
        self.assertEqual(len(spec.subtasks), 6)
        self.assertTrue(all(len(t) == 240 for t in spec.subtasks))

    def test_empty_question_does_not_drop_filter_words(self) -> None:
        from app.agent_core.intent_layer import IntentDecision
        from app.agent_core.spec import TaskSpec

        decision = IntentDecision(
            intent="multi_task", raw_intent="multi_task", scope="group",
            target="", answer_shape="text", preferred_tools=(),
            required_evidence=(), route="planner", confidence=0.8,
            conflicts=(), rationale="", need_clarify=False,
            clarify_question="")
        # 直接构造（无 question）时不得凭空原文把含筛选词的子问题当编造过滤
        raw = {"intent": "role_members", "slots": {},
               "sub_questions": [{"text": "今天有哪些男工程师"}],
               "sub_questions_source": "model"}
        updated = decision.apply_to(raw)
        self.assertEqual(len(updated["task_spec"]["sub_questions"]), 1)

    def test_resolve_apply_to_syncs_task_spec_for_multi_task_upgrade(self) -> None:
        from app.agent_core.intent_layer import resolve_intent_decision

        question = "群里有几个机器人？根据他们的名字猜一下他们的性别和用途"
        raw = {
            "intent": "group_members", "confidence": 0.9, "scope": "group",
            "slots": {"subtasks": []}, "sub_questions_source": "model",
            "sub_questions": [
                {"text": "群里有几个机器人", "answer_type": "count"},
                {"text": "根据名字猜性别和用途", "answer_type": "text"},
            ],
        }
        decision = resolve_intent_decision(question, raw)
        self.assertTrue(decision.intent == "multi_task")
        updated = decision.apply_to(raw)
        self.assertEqual(updated["intent"], "multi_task")
        self.assertEqual(updated["slots"]["subtasks"],
                         ["群里有几个机器人", "根据名字猜性别和用途"])
        self.assertEqual(updated["task_spec"]["subtasks"],
                         ["群里有几个机器人", "根据名字猜性别和用途"])

    def test_multi_task_executor_falls_back_when_task_spec_stale(self) -> None:
        import time
        from unittest.mock import AsyncMock, patch
        from app.runtime import reply_bot

        intent = {
            "intent": "multi_task",
            "slots": {"subtasks": ["查机器人", "猜用途"]},
            "task_spec": {"subtasks": []},  # 升级前旧快照
        }
        captured: dict = {}

        async def fake_compose(turn, **kwargs):
            captured["text"] = turn.answer
            return True

        with patch.object(reply_bot, "compose_turn", fake_compose), \
                patch.object(reply_bot, "record_history", lambda *a, **k: None):
            handled = asyncio.run(reply_bot.maybe_answer_multi_task(
                "cid", "张三", "oid", "查机器人并猜用途", intent,
                time.monotonic() + 1, False))
        self.assertTrue(handled)
        self.assertIn("查机器人", captured.get("text", ""))
        self.assertIn("猜用途", captured.get("text", ""))


if __name__ == "__main__":
    unittest.main()
