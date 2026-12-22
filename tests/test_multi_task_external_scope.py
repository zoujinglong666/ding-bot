# -*- coding: utf-8 -*-
"""2026-12-16：多任务里混入外部话题，整条消息被压成一次联网搜索。

事故原话（trace t1d1f23b5）：

    先去搜索采购文档然后搜索深圳天气然后再私聊梁家存说下来吃饭快点

模型已经正确输出 ``multi_task`` + 3 个 ``subtasks``，但 ``intent_layer`` 用整句
``scope=external``（来自「深圳天气」一个子句）把 ``multi_task`` 改写成
``web_search``。结果 ``maybe_answer_multi_task`` 进不去，三个子问题连同各自
该走的工具（search_drive / search_web / send_dm）一起丢失，只剩一次把整句话
当检索词的联网搜索。

不变量：范围改写只作用于原子意图；复合意图没有「整体范围」，范围由每个子问题
各自裁决（``_subtask_routing_intent`` → ``classify_intent`` → ``dispatch_intent``）。
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.intent_layer import resolve_intent_decision  # noqa: E402

QUESTION = "先去搜索采购文档然后搜索深圳天气然后再私聊梁家存说下来吃饭快点"
SUBTASKS = ["搜索采购文档", "搜索深圳天气", "私聊梁家存说下来吃饭快点"]
RAW = {
    "intent": "multi_task",
    "source": "llm",
    "confidence": 0.9,
    "slots": {"subtasks": list(SUBTASKS)},
}


class TestMultiTaskExternalScope(unittest.TestCase):
    def test_composite_intent_not_collapsed(self) -> None:
        """整句含外部话题时，multi_task 不得被改写成 web_search。"""
        decision = resolve_intent_decision(QUESTION, dict(RAW))
        self.assertEqual(decision.intent, "multi_task")
        self.assertEqual(decision.raw_intent, "multi_task")
        self.assertNotIn("问题指向外部信息", "；".join(decision.conflicts))

    def test_subtasks_kept_for_dispatch(self) -> None:
        """裁决回写后三个子任务必须还在，否则多任务执行器拿不到任务。"""
        merged = resolve_intent_decision(QUESTION, dict(RAW)).apply_to(dict(RAW))
        self.assertEqual(merged["intent"], "multi_task")
        self.assertEqual(merged["slots"]["subtasks"], SUBTASKS)

    def test_atomic_model_intent_preserved(self) -> None:
        """原子意图由模型决定；外部范围只记录 scope，不按规则改写意图。"""
        decision = resolve_intent_decision(
            "深圳今天天气怎么样",
            {"intent": "general", "source": "llm", "confidence": 0.8})
        self.assertEqual(decision.intent, "general")
        self.assertEqual(decision.raw_intent, "general")
        self.assertEqual(decision.scope, "external")
        # 模型自己判成 web_search 时原样保留
        web = resolve_intent_decision(
            "深圳今天天气怎么样",
            {"intent": "web_search", "source": "llm", "confidence": 0.8})
        self.assertEqual(web.intent, "web_search")

    def test_degenerate_multi_task_preserved(self) -> None:
        """模型输出 multi_task 时裁决层不改写；子任务数量由模型/执行层负责。"""
        single = dict(RAW, slots={"subtasks": ["深圳今天天气怎么样"]})
        decision = resolve_intent_decision("深圳今天天气怎么样", single)
        self.assertEqual(decision.intent, "multi_task")
        kept = decision.apply_to(dict(single))
        self.assertEqual(kept["slots"]["subtasks"], ["深圳今天天气怎么样"])


class TestTraceRecordsFinalIntent(unittest.TestCase):
    def test_trace_intent_is_final_not_model_raw(self) -> None:
        """trace.intent 记最终执行的意图，改写前的名字另存 intent_raw。

        事故排查时 request_traces 写着 multi_task、[INTENT-GATE] 写着 web_search，
        两条记录互相矛盾，正是这里只记了模型原始意图。
        """
        token = reply_bot.TRACE_DATA.set({})
        try:
            reply_bot._trace_intent(
                types.SimpleNamespace(raw_intent="multi_task"),
                {"intent": "web_search"})
            data = reply_bot.TRACE_DATA.get() or {}
        finally:
            reply_bot.TRACE_DATA.reset(token)
        self.assertEqual(data.get("intent"), "web_search")
        self.assertEqual(data.get("intent_raw"), "multi_task")


if __name__ == "__main__":
    unittest.main()
