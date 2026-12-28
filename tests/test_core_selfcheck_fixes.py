# -*- coding: utf-8 -*-
"""2026-12-08 Agent 核心自检修复的回归集合。

每条用例对应一条明确修复，覆盖隐私边界、投递安全、日志可靠性、
Outbox 恢复、abort 门控、回调并发与记忆门禁。
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import bot  # noqa: E402
from app.runtime import dm_entry  # noqa: E402
from app.flows import leave_flow  # noqa: E402
from app.runtime import message_delivery as md  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core import log_store  # noqa: E402
from app.agent_core.confidence import calibrate  # noqa: E402
from app.agent_core.memory_guard import check_memory_write  # noqa: E402
from app.agent_core.outbox import Outbox, make_key  # noqa: E402

OWNER_A = "owner-a"
OWNER_B = "owner-b"
CID_A = "cid-self-a"
CID_B = "cid-self-b"


class _Semantics:
    risk_flags: set[str] = set()
    command: str = ""
    decision = SimpleNamespace(
        as_log_dict=lambda: {}, raw_intent="", intent="", conflicts=(), route="",
        apply_to=lambda d: d)

    def as_log_dict(self) -> dict:
        return {}


class TestPrivacyAndDelivery(unittest.TestCase):
    def setUp(self) -> None:
        dm_entry.clear()

    def tearDown(self) -> None:
        dm_entry.clear()

    def test_owner_specific_direct_chat_mapping(self) -> None:
        """P1-2：每个管理员只能使用自己的自聊会话。"""
        dm_entry.register(CID_A, OWNER_A)
        dm_entry.register(CID_B, OWNER_B)
        self.assertEqual(dm_entry.chat_id_for(OWNER_A), CID_A)
        self.assertEqual(dm_entry.chat_id_for(OWNER_B), CID_B)
        self.assertTrue(dm_entry.is_owner_of(CID_B, OWNER_B))
        self.assertFalse(dm_entry.is_owner_of(CID_B, OWNER_A))

    def test_unknown_group_id_never_falls_back_to_default_webhook(self) -> None:
        """P1-3：非空但未识别的群 ID 必须拒绝投递。"""
        cfg = SimpleNamespace(chat_id="cid-default")
        with patch.object(md, "_DEFAULT_CONFIG", cfg), \
             patch.object(md, "EXTRA_GROUP_DELIVERIES", {}), \
             patch.object(md, "ROBOT_WEBHOOK", "https://example.invalid?access_token=x"):
            self.assertEqual(md._group_delivery("cid-unknown").webhook, "")
            self.assertEqual(md._group_delivery("").webhook,
                             "https://example.invalid?access_token=x")

    def test_private_content_is_redacted_for_logs_and_history(self) -> None:
        """P1-4：私聊原文不进入本地日志/历史。"""
        dm_entry.register(CID_A, OWNER_A)
        self.assertEqual(rb._safe_log_text(CID_A, "明天请一天病假，事由：看病"),
                         "（私聊内容已脱敏）")
        self.assertEqual(rb._safe_log_text("cid-group", "公开问题"), "公开问题")

    def test_group_leave_fails_closed_when_dm_unavailable(self) -> None:
        """P1-1：私聊不可用时，群里不展示任何请假详情。"""
        dm_entry.clear()
        old_admins = list(rb.ADMIN_IDS)
        rb.ADMIN_IDS[:] = [OWNER_A]
        evt = {"conversation_id": "cid-group", "sender": "邹京龙",
               "sender_open_dingtalk_id": OWNER_A, "content": "明天请一天病假"}
        try:
            with patch.object(rb, "is_group_allowed", return_value=True), \
                 patch.object(rb, "analyze_content", return_value=_Semantics()), \
                 patch.object(rb, "journal_emit", return_value=None), \
                 patch.object(rb, "maybe_handle_proxy_command", AsyncMock(return_value=False)), \
                 patch.object(rb, "maybe_handle_merge_command", AsyncMock(return_value=False)), \
                 patch.object(rb, "describe_inbound_image", AsyncMock(return_value=None)), \
                 patch.object(leave_flow, "load_draft", return_value=None), \
                 patch.object(rb, "classify_intent_llm", AsyncMock(return_value={
                     "intent": "leave_create", "capability": "leave_create",
                     "source": "llm", "confidence": 0.9, "slots": {},
                     "sub_questions": [{"text": "明天请一天病假", "answer_type": "text"}],
                     "plan": [], "next_action": "commit"})), \
                 patch.object(rb, "_redirect_leave_to_dm", AsyncMock(return_value=False)), \
                 patch.object(rb, "maybe_continue_leave", AsyncMock(return_value=None)), \
                 patch.object(rb, "_leave_fast_run",
                              side_effect=AssertionError("私聊不可用时不得生成群内方案")), \
                 patch.object(rb, "send_reply", AsyncMock(return_value=False)) as send, \
                 patch.object(rb, "record_history") as history:
                asyncio.run(rb._handle_event_impl(evt, "明天请一天病假"))
        finally:
            rb.ADMIN_IDS[:] = old_admins
        self.assertEqual(send.await_count, 1)
        text = str(send.await_args.args[1])
        self.assertIn("私聊入口暂不可用", text)
        self.assertNotIn("病假", text)
        history.assert_not_called()  # P2-3：投递失败不写历史


class TestReliabilityFixes(unittest.TestCase):
    def test_abort_is_never_overridden_by_actionable_plan(self) -> None:
        """P2-1：abort 在门禁层仍是 reject；校准层只记观测、不再产出澄清决策。"""
        from app.agent_core.intent_contract import decide_gate, normalize_mode
        data = {"source": "llm", "confidence": 0.0, "evidence": [],
                "competing_intents": [], "ambiguity": {"type": "none"},
                "next_action": "abort", "plan": [{"step": 1}],
                "slots": {"action": "query_leave"}}
        out = calibrate(data)
        self.assertNotIn("should_clarify", out)
        self.assertIn("abort_not_overridden_by_plan", out["reasons"])
        mode = normalize_mode(data)
        self.assertEqual(mode, "reject")
        self.assertEqual(decide_gate({**data, "mode": mode}), "reject")

    def test_outbox_key_uses_time_window(self) -> None:
        """P1-6：同正文隔一个时间桶允许再次投递。"""
        args = ("cid", "send_dm", "张三", "commits", "正文")
        with patch("app.agent_core.outbox.time.time", return_value=100):
            k1 = make_key(*args, window_seconds=30)
        with patch("app.agent_core.outbox.time.time", return_value=110):
            k2 = make_key(*args, window_seconds=30)
        with patch("app.agent_core.outbox.time.time", return_value=200):
            k3 = make_key(*args, window_seconds=30)
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)

    def test_stale_pending_can_be_reclaimed(self) -> None:
        """P1-6：崩溃遗留的 pending 允许恢复重试。"""
        with tempfile.TemporaryDirectory() as tmp, \
             patch("app.agent_core.outbox.RECOVERY_SECONDS", 1):
            box = Outbox(str(Path(tmp) / "outbox.sqlite"))
            self.assertTrue(box.claim("k", "send_dm", "cid", "张三", "commits", "h"))
            self.assertFalse(box.claim("k", "send_dm", "cid", "张三", "commits", "h"))
            conn = sqlite3.connect(box.path)
            conn.execute("UPDATE outbox SET updated_at='1970-01-01T00:00:00' "
                         "WHERE idempotency_key='k'")
            conn.commit()
            conn.close()
            self.assertTrue(box.claim("k", "send_dm", "cid", "张三", "commits", "h"))

    def test_log_queue_overflow_writes_audit_synchronously(self) -> None:
        """P1-5：队列满时审计同步落库，且不在锁内调用 print。"""
        # 只把队列上限压到 0：后台 worker 会并发修改 _PENDING，
        # 直接 patch 计数器会在恢复时写回旧值，导致后续 flush 偶发超时。
        with patch.object(log_store, "_QUEUE_MAX", 0), \
             patch.object(log_store, "_write_sync", return_value=True) as sync:
            log_store._enqueue("audit", {"tool": "submit_leave", "ok": False})
        sync.assert_called_once()

    def test_callback_failure_releases_dedupe_key(self) -> None:
        """P2-2：失败任务回滚 msgId，允许钉钉重试。"""
        bot.processed_msg_ids["msg-fail"] = None
        with patch.object(bot, "process_message", AsyncMock(side_effect=RuntimeError("boom"))):
            with self.assertRaises(RuntimeError):
                asyncio.run(bot._run_callback_task("msg-fail", {}, "conv-1"))
        self.assertNotIn("msg-fail", bot.processed_msg_ids)


class TestMemoryGuardFix(unittest.TestCase):
    def test_fact_with_extra_unsupported_conclusion_is_rejected(self) -> None:
        """P2-4：字段命中不能掩盖同条记忆里的额外虚构结论。"""
        out = check_memory_write(
            "姓名：张三，职位：CEO，且经常无偿加班", "Fact",
            "姓名：张三，职位：CEO", [])
        self.assertFalse(out.allowed)
        self.assertIn("字段之外", out.reason)

    def test_normal_grounded_fact_still_allowed(self) -> None:
        out = check_memory_write(
            "姓名：张三，职位：CEO", "Fact", "姓名：张三，职位：CEO", [])
        self.assertTrue(out.allowed)


if __name__ == "__main__":
    unittest.main()
