# -*- coding: utf-8 -*-
"""P0 回归：澄清状态机 / 工具可见性 / 约束透传 的单一归属点。

事故（2026-12-21，trace t230d67fb / ta710d167 / tfaea8d2a）：
「查询百家姓中的第1个和第3个姓氏的人员。各查5个。」被模型判 general +
ask_clarify，但 normalize_mode 的 general 快捷分支把 ask_clarify 吞成 answer，
INTENT-GATE 继续放行、且纯文本澄清没有挂起；用户两次补充（走补偿补投）都
绕过 pending 合并被当成新问题；最后「我们公司全体员工」被 whole_org 快路径
直接答成全集团 708 人，原问题的姓氏与数量约束全部丢失。
"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.fast_path import model_allows_fast_path  # noqa: E402
from app.agent_core.intent_contract import decide_gate, normalize_mode  # noqa: E402
from app.agent_core.pipeline.plan import eligible_fast_paths  # noqa: E402
from app.runtime import reply_bot  # noqa: E402

ORIGINAL = "查询百家姓中的第1个和第3个姓氏的人员。各查5个。"
SUPPLEMENT = "我们公司全体员工"


def _evt(cid: str, sender_oid: str = "oid-zjl", sender: str = "邹京龙",
         content: str = "") -> dict:
    return {"conversation_id": cid, "sender": sender,
            "sender_open_dingtalk_id": sender_oid,
            "sender_id": "uid-zjl", "content": content}


class TestClarifyDecisionSingleOwner(unittest.TestCase):
    def test_general_explicit_ask_clarify_survives(self) -> None:
        self.assertEqual(
            normalize_mode({"intent": "general", "next_action": "ask_clarify"}),
            "clarify")
        self.assertEqual(
            decide_gate({"intent": "general", "next_action": "ask_clarify",
                         "confidence": 0.5}), "clarify")
        # 既有的闲聊/开放语义默认 answer 契约保持不变
        self.assertEqual(
            normalize_mode({"intent": "chitchat", "next_action": "commit"}),
            "answer")
        self.assertEqual(
            normalize_mode({"intent": "general", "next_action": "commit"}),
            "answer")
        self.assertEqual(
            decide_gate({"intent": "chitchat", "mode": "answer",
                         "confidence": 0.2}), "continue")
        # 显式 mode 仍然优先于 next_action
        self.assertEqual(
            normalize_mode({"mode": "answer", "next_action": "ask_clarify"}),
            "answer")


class TestOpenSemanticsToolVisibility(unittest.TestCase):
    def test_general_prompt_tools_match_execution_catalog(self) -> None:
        prior = {"intent": "general", "slots": {}, "confidence": 0.5,
                 "source": "llm"}
        tools = reply_bot._intent_prompt_tools(prior, ORIGINAL)
        allowed = reply_bot._intent_allowed_tools(prior, False, ORIGINAL)
        self.assertIn("search_contact", tools)
        self.assertEqual(tools, allowed)
        # 写操作/owner 工具仍不得进入意图 prompt
        self.assertFalse(tools & reply_bot.WRITE_TOOLS)
        self.assertFalse(tools & reply_bot.OWNER_ONLY_TOOLS)


class TestIntentGateParksClarify(unittest.TestCase):
    def _run_stage_intent(self, evt: dict, model_intent: dict):
        ctx = reply_bot._TurnState(
            evt=evt, question=ORIGINAL, chat_id=str(evt["conversation_id"]),
            is_dm=False, sender=evt.get("sender", ""),
            sender_id=evt.get("sender_open_dingtalk_id", ""),
            admin=False, media_only=False, raw_text=ORIGINAL,
            deadline=time.monotonic() + 60)
        vr = {"accepted": False, "intent": "", "score": 0.0, "margin": 0.0,
              "reason": "below_threshold", "backend": "local", "candidates": []}
        with patch.object(reply_bot, "semantic_route", return_value=vr), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)), \
                patch.object(reply_bot, "compose_turn",
                             AsyncMock(return_value=True)):
            asyncio.run(reply_bot._stage_intent(ctx))
        return ctx

    def test_gate_clarify_registers_pending_and_sends(self) -> None:
        cid = "cid-gate-clarify-p0"
        reply_bot.pending_clarifies.pop(cid, None)
        try:
            self._run_stage_intent(
                _evt(cid),
                {"intent": "general", "goal": "查百家姓对应人员",
                 "confidence": 0.5, "need_clarify": True,
                 "next_action": "ask_clarify", "clarify_question": "是赵和孙吗？",
                 "source": "llm", "slots": {}, "plan": [],
                 "sub_questions": [], "evidence": [{"quote": "百家姓"}]})
            pend = reply_bot.pending_clarifies.get(cid)
            self.assertTrue(pend, "INTENT-GATE clarify 必须登记挂起")
            self.assertEqual(pend["original"], ORIGINAL)
            self.assertEqual(pend["options"], [])
        finally:
            reply_bot.pending_clarifies.pop(cid, None)

    def test_merged_question_flag_blocks_whole_org_fast_path(self) -> None:
        cid = "cid-merged-whole-org"
        reply_bot.pending_clarifies.pop(cid, None)
        evt = {**_evt(cid), "_clarify_merged": True, "_skip_clarify": True}
        combined = f"{ORIGINAL}（我的意思是：{SUPPLEMENT}）"
        ctx = reply_bot._TurnState(
            evt=evt, question=combined, chat_id=cid, is_dm=False,
            sender=evt["sender"], sender_id=evt["sender_open_dingtalk_id"],
            admin=False, media_only=False, raw_text=combined,
            deadline=time.monotonic() + 60)
        vr = {"accepted": False, "intent": "", "score": 0.0, "margin": 0.0,
              "reason": "below_threshold", "backend": "local", "candidates": []}
        model_intent = {
            "intent": "whole_org", "goal": "查全公司员工", "confidence": 0.95,
            "source": "llm", "scope": "org", "slots": {"category": "员工"},
            "plan": [{"step": 1, "action": "probe_data", "input": {"tool": "search_contact"}}],
            "sub_questions": [], "evidence": [{"quote": "我们公司全体员工"}]}
        with patch.object(reply_bot, "semantic_route", return_value=vr), \
                patch.object(reply_bot, "classify_intent_llm",
                             AsyncMock(return_value=model_intent)):
            asyncio.run(reply_bot._stage_intent(ctx))
        self.assertTrue(ctx.intent.get("_clarify_merged"),
                        "合并补充的标记必须进入 intent_decision")
        self.assertFalse(model_allows_fast_path(
            "whole_org", ctx.intent, "org", combined))
        self.assertNotIn("whole_org",
                         eligible_fast_paths(ctx.intent, "org", combined))


class TestUnifiedPendingClarifyConsumption(unittest.TestCase):
    def setUp(self) -> None:
        self.cid = "cid-clarify-consume-p0"
        reply_bot.pending_clarifies.pop(self.cid, None)

    def tearDown(self) -> None:
        reply_bot.pending_clarifies.pop(self.cid, None)

    def _park(self) -> None:
        reply_bot._park_text_clarify(_evt(self.cid), ORIGINAL)

    def test_consume_merges_and_marks_enqueued(self) -> None:
        self._park()
        queue: asyncio.Queue = asyncio.Queue()
        outcome = reply_bot._consume_pending_clarify(
            _evt(self.cid, content=SUPPLEMENT), queue)
        self.assertEqual(outcome, "enqueued")
        self.assertNotIn(self.cid, reply_bot.pending_clarifies)
        enq_evt, question = queue.get_nowait()
        self.assertIn(ORIGINAL, question)
        self.assertIn(SUPPLEMENT, question)
        self.assertTrue(enq_evt.get("_skip_clarify"))
        self.assertTrue(enq_evt.get("_clarify_merged"))

    def test_non_asker_does_not_consume_pending(self) -> None:
        self._park()
        queue: asyncio.Queue = asyncio.Queue()
        outcome = reply_bot._consume_pending_clarify(
            _evt(self.cid, sender_oid="oid-other", sender="李四",
                 content=SUPPLEMENT), queue)
        self.assertEqual(outcome, "ignored")
        self.assertIn(self.cid, reply_bot.pending_clarifies)
        self.assertTrue(queue.empty())

    def test_expired_pending_is_cleaned(self) -> None:
        self._park()
        pend = reply_bot.pending_clarifies.get(self.cid)
        reply_bot.pending_clarifies[self.cid] = {**pend, "expires": time.time() - 1}
        queue: asyncio.Queue = asyncio.Queue()
        with patch.object(reply_bot, "spawn"), \
                patch.object(reply_bot, "_say", return_value=None):
            outcome = reply_bot._consume_pending_clarify(
                _evt(self.cid, content=SUPPLEMENT), queue)
        self.assertEqual(outcome, "ignored")
        self.assertNotIn(self.cid, reply_bot.pending_clarifies)
        self.assertTrue(queue.empty())

    def test_catchup_consumes_non_mention_supplement(self) -> None:
        self._park()
        queue: asyncio.Queue = asyncio.Queue()
        messages = [{"messageId": "m-catchup-1", "sender": "邹京龙",
                     "senderId": "oid-zjl", "text": SUPPLEMENT}]
        reply_bot._process_catchup_messages(self.cid, messages, queue)
        self.assertNotIn(self.cid, reply_bot.pending_clarifies)
        enq_evt, question = queue.get_nowait()
        self.assertIn(ORIGINAL, question)
        self.assertIn(SUPPLEMENT, question)
        self.assertTrue(enq_evt.get("_clarify_merged"))
        # 已消费的消息标记去重，事件流晚到不会重复处理
        self.assertFalse(reply_bot.mark_message_seen("m-catchup-1"))

    def test_catchup_unrelated_non_mention_not_marked(self) -> None:
        queue: asyncio.Queue = asyncio.Queue()
        messages = [{"messageId": "m-catchup-2", "sender": "邹京龙",
                     "senderId": "oid-zjl", "text": "随便聊聊"}]
        reply_bot._process_catchup_messages(self.cid, messages, queue)
        self.assertTrue(queue.empty())
        # 交给事件流正常处理，补偿不得抢先标记为已见
        self.assertTrue(reply_bot.mark_message_seen("m-catchup-2"))


if __name__ == "__main__":
    unittest.main()
