# -*- coding: utf-8 -*-
"""提示词基线回归：防止提示词无感知漂移，同时验证门禁本身有效。"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.prompt_baseline import (collect_prompts, compare_baseline,  # noqa: E402
                                   load_baseline)

CORE_KEYS = (
    "app/intent/agent_intent.py:<module>:INTENT_SYSTEM_PROMPT",
    "app/intent/agent_planning.py:<module>:PLANNER_SYSTEM",
    "app/runtime/bot.py:<module>:SYSTEM_PROMPT",
    "app/runtime/reply_bot.py:_gen_clarify_options:prompt",
    "app/runtime/reply_bot.py:answer_with_tools:strict_prompt",
)


class TestPromptBaseline(unittest.TestCase):
    def test_no_prompt_drift(self) -> None:
        problems = compare_baseline(collect_prompts(), load_baseline())
        self.assertEqual(problems, [], "\n".join(problems))

    def test_core_prompts_are_registered(self) -> None:
        baseline = load_baseline()
        items = baseline["items"]
        for key in CORE_KEYS:
            self.assertIn(key, items)
        self.assertGreaterEqual(len(items), 5)
        for key, value in items.items():
            self.assertEqual(len(str(value["sha256"])), 64, key)
            self.assertGreaterEqual(int(value["chars"]), 40, key)

    def test_collect_is_deterministic(self) -> None:
        self.assertEqual(collect_prompts(), collect_prompts())

    def test_gate_detects_drift(self) -> None:
        baseline = copy.deepcopy(load_baseline())
        key = CORE_KEYS[0]
        baseline["items"][key]["sha256"] = "0" * 64
        problems = compare_baseline(collect_prompts(), baseline)
        self.assertTrue(any("提示词已变更" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
