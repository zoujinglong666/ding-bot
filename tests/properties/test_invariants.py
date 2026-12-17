# -*- coding: utf-8 -*-
"""隐式不变量：有限域穷举证明 + 随机反例搜索 + AST 静态不变量。"""
from __future__ import annotations

import ast
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import message_delivery as md  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core.intent_exemplars import (  # noqa: E402
    ALLOWED_INTENTS, INTENT_EXEMPLARS, INTENT_HINTS,
)
from app.agent_core.intent_layer import _FAST_PATH_INTENTS, _infer_scope  # noqa: E402
from app.intent.agent_intent import INTENT_TOOLS, mark_abstain  # noqa: E402
from app.intent.agent_intent import ABSTAIN_INTENT  # noqa: E402

MAX = 40


class TestFiniteDomainProofs(unittest.TestCase):
    """有限域上的穷举即证明：把所有合法元素枚举完，不存在漏网之鱼。"""

    def test_intent_registry_closure_proven_by_exhaustion(self) -> None:
        self.assertEqual(set(ALLOWED_INTENTS), set(INTENT_EXEMPLARS))
        self.assertEqual(set(ALLOWED_INTENTS), set(INTENT_HINTS))
        for intent in ALLOWED_INTENTS:
            self.assertGreaterEqual(len(INTENT_EXEMPLARS[intent]), 2)
            self.assertTrue(INTENT_HINTS[intent])
        for bucket in (INTENT_TOOLS,):
            for intent, tools in bucket.items():
                self.assertIn(intent, ALLOWED_INTENTS)
                self.assertLessEqual(tools, set(rb.TOOL_REGISTRY))
        # 快路径里的历史意图只能是明确登记的两个，不是漂移进来的幽灵标签。
        legacy = {"group_owner", "top_leader"}
        self.assertLessEqual(set(_FAST_PATH_INTENTS) - set(ALLOWED_INTENTS), legacy)

    def test_no_bare_zip_call_proven_by_ast(self) -> None:
        bad: list[str] = []
        for path in ROOT.rglob("*.py"):
            if ".git" in path.parts or "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                        and node.func.id == "zip" \
                        and not any(k.arg == "strict" for k in node.keywords):
                    bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(bad, [], "存在未显式声明 strict 的 zip 调用")

    def test_no_unguarded_create_task_proven_by_ast(self) -> None:
        path = Path(rb.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        bad = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "create_task"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "asyncio"):
                continue
            owner = node
            while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = parents[owner]
            if not (isinstance(owner, ast.FunctionDef) and owner.name == "spawn"):
                bad.append(node.lineno)
        self.assertEqual(bad, [], f"create_task 只允许出现在 spawn 内，实际行号 {bad}")


class TestFalsifiableInvariants(unittest.TestCase):
    @settings(deadline=None)
    @given(st.text(min_size=0, max_size=40))
    def test_scope_inference_is_deterministic(self, q: str) -> None:
        self.assertEqual(_infer_scope(q, "general", "", ""),
                         _infer_scope(q, "general", "", ""))

    @settings(deadline=None)
    @given(st.sampled_from(["llm", "vector", "rule-fallback", "rate-limit", "fallback"]),
           st.sampled_from(["general", "leader", "abstain"]),
           st.text(min_size=0, max_size=20))
    def test_abstain_never_reaches_tool_chain(self, source: str, intent: str, extra: str) -> None:
        result = mark_abstain({"intent": intent, "source": source,
                               "confidence": 0.5, "clarify_question": extra})
        if result["intent"] != ABSTAIN_INTENT:
            return  # 该属性只约束 abstain 路径
        with patch.object(rb, "IntentDispatcher", side_effect=AssertionError("进入工具链")):
            tag, answer = asyncio.run(rb.dispatch_intent(
                result, "cid", "sender", "问题", "oid"))
        self.assertIsNone(tag)
        self.assertEqual(answer, result.get("clarify_question") or rb.ABSTAIN_CLARIFY)

    @settings(deadline=None)
    @given(st.integers(min_value=0, max_value=400),
           st.lists(st.text(min_size=1, max_size=6), max_size=20))
    def test_all_state_tables_bounded_after_prune(self, n: int, keys: list[str]) -> None:
        old = {name: getattr(rb, name) for name in
               ("_skip_logged", "_DECISION_MEMO", "_relevance_checked_at",
                "last_people", "_seen_content", "_WRITE_SEEN",
                "_card_expired_notice", "_queue_notice_at")}
        try:
            for name in list(old):
                setattr(rb, name, {})
            for i in range(n):
                rb._skip_logged[f"c{i}"] = None
            for key in keys:
                rb._DECISION_MEMO[(key, "s", "q", False)] = (1.0, None)
            rb._prune_global_state()
            for name, table in old.items():
                self.assertLessEqual(len(getattr(rb, name)), rb._ROUTE_STATE_MAX, name)
        finally:
            for name, value in old.items():
                setattr(rb, name, value)


class FakeResponse:
    status = 200

    async def json(self, content_type=None):
        return {"errcode": 0}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    calls: list[int] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def post(self, *args, **kwargs):
        self.calls.append(1)
        return FakeResponse()


class TestDeliveryIdempotence(unittest.TestCase):
    @settings(deadline=None)
    @given(st.text(min_size=1, max_size=30), st.text(min_size=1, max_size=10))
    def test_same_payload_within_window_posted_once(self, text: str, key: str) -> None:
        FakeSession.calls.clear()
        md._recent_sends.clear()
        with patch.object(md.aiohttp, "ClientSession", FakeSession), \
                patch.object(md, "ROBOT_WEBHOOK", "https://x.invalid?access_token=t"):
            first = asyncio.run(md._post_chunk(text, key, "cidX"))
            second = asyncio.run(md._post_chunk(text, key, "cidX"))
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertEqual(len(FakeSession.calls), 1)


if __name__ == "__main__":
    unittest.main()
