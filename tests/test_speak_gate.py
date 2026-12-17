# -*- coding: utf-8 -*-
"""发言决策层单元测试：硬约束优先、LLM 降级、审计留痕。"""
import asyncio
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from app.agent_core import log_store
from app.agent_core import speak_gate as sg


def _local_ts(hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, 4, hour, minute, 0).timestamp()


def trigger(kind: str = "message", trace_id: str = "t1", salience: float = 0.8,
            evidence: dict | None = None) -> dict:
    return {
        "kind": kind, "source": "test", "chat_id": "c1", "actor": "张三",
        "salience": salience, "ts": "2026-12-04T10:00:00.000",
        "evidence": evidence if evidence is not None else {"trace_id": trace_id},
    }


async def _llm_yes(prompt: str) -> str:
    return '{"speak": true, "reason": "有话想说"}'


async def _llm_no(prompt: str) -> str:
    return '{"speak": false, "reason": "没什么可说的"}'


async def _llm_bad(prompt: str) -> str:
    return "不是 JSON"


async def _llm_error(prompt: str) -> str:
    raise RuntimeError("模型挂了")


class SpeakGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_speak = os.environ.get("SPEAK_GATE_DB")
        cls.orig_log = os.environ.get("AGENT_LOG_DB")
        h1 = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h1.close()
        h2 = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        h2.close()
        cls.tmp_speak, cls.tmp_log = h1.name, h2.name
        os.environ["SPEAK_GATE_DB"] = cls.tmp_speak
        os.environ["AGENT_LOG_DB"] = cls.tmp_log
        cls.orig_db_path = log_store.DB_PATH
        cls.orig_initialized = log_store._INITIALIZED
        log_store.DB_PATH = Path(cls.tmp_log)
        log_store._INITIALIZED = False
        cls.caps = (sg.DAILY_CAP, sg.COOLDOWN_SEC, sg.DEDUP_WINDOW_SEC,
                    sg.MIN_SALIENCE, sg.QUIET_START, sg.QUIET_END)

    @classmethod
    def tearDownClass(cls):
        (sg.DAILY_CAP, sg.COOLDOWN_SEC, sg.DEDUP_WINDOW_SEC,
         sg.MIN_SALIENCE, sg.QUIET_START, sg.QUIET_END) = cls.caps
        log_store.DB_PATH = cls.orig_db_path
        log_store._INITIALIZED = cls.orig_initialized
        for key, orig in (("SPEAK_GATE_DB", cls.orig_speak),
                          ("AGENT_LOG_DB", cls.orig_log)):
            if orig is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = orig
        for path in (cls.tmp_speak, cls.tmp_log):
            try:
                os.unlink(path)
            except OSError:
                pass

    def setUp(self):
        sg.DAILY_CAP, sg.COOLDOWN_SEC = 6, 300
        sg.DEDUP_WINDOW_SEC, sg.MIN_SALIENCE = 600, 0.4
        sg.QUIET_START, sg.QUIET_END = "23:00", "08:00"
        with sg._LOCK, sg._connect() as conn:
            conn.execute("DELETE FROM speak_decisions")

    def _decide(self, trig, ctx=None, llm=_llm_yes, now=None):
        ctx = ctx or sg.GateContext(chat_id="c1", work_hours=True,
                                    salience=float(trig.get("salience") or 0))
        return asyncio.run(sg.decide(trig, ctx, llm_fn=llm, now=now or _local_ts(10)))

    def test_quiet_hours_cross_midnight(self):
        self.assertTrue(sg.in_quiet_hours(_local_ts(7)))
        self.assertTrue(sg.in_quiet_hours(_local_ts(23, 30)))
        self.assertFalse(sg.in_quiet_hours(_local_ts(10)))

    def test_quiet_hours_bypass_hard_gate_without_llm(self):
        called = []

        async def llm(prompt):
            called.append(prompt)
            return '{"speak": true, "reason": "x"}'

        d = self._decide(trigger(), ctx=sg.GateContext(
            chat_id="c1", work_hours=False, salience=0.8), llm=llm)
        self.assertFalse(d.speak)
        self.assertEqual(d.hard_gate, "quiet_hours")
        self.assertEqual(called, [])

    def test_low_salience_rejected_before_llm(self):
        called = []

        async def llm(prompt):
            called.append(prompt)
            return '{"speak": true, "reason": "x"}'

        d = self._decide(trigger(salience=0.1), llm=llm)
        self.assertFalse(d.speak)
        self.assertEqual(d.hard_gate, "low_salience")
        self.assertEqual(called, [])

    def test_llm_speak_and_no(self):
        yes = self._decide(trigger(trace_id="a"), now=_local_ts(10))
        self.assertTrue(yes.speak)
        self.assertEqual(yes.llm_action, sg.SPEAK)
        no = self._decide(trigger(trace_id="b"), llm=_llm_no,
                          now=_local_ts(10, 6))
        self.assertFalse(no.speak)
        self.assertEqual(no.llm_action, sg.SUPPRESS)

    def test_no_llm_fail_closed(self):
        d = self._decide(trigger(), llm=None)
        self.assertFalse(d.speak)
        self.assertIn("未配置", d.reason)

    def test_llm_bad_output_fail_closed(self):
        d = self._decide(trigger(), llm=_llm_bad)
        self.assertFalse(d.speak)
        self.assertIn("无法解析", d.reason)

    def test_llm_exception_fail_closed(self):
        d = self._decide(trigger(), llm=_llm_error)
        self.assertFalse(d.speak)
        self.assertIn("RuntimeError", d.reason)

    def test_dedup_window(self):
        first = self._decide(trigger(trace_id="same"), now=_local_ts(10))
        again = self._decide(trigger(trace_id="same"), now=_local_ts(10, 5))
        self.assertTrue(first.speak)
        self.assertFalse(again.speak)
        self.assertEqual(again.hard_gate, "dedup")

    def test_cooldown(self):
        first = self._decide(trigger(trace_id="a"), now=_local_ts(10))
        second = self._decide(trigger(trace_id="b"), now=_local_ts(10, 2))
        after = self._decide(trigger(trace_id="c"), now=_local_ts(10, 6))
        self.assertTrue(first.speak)
        self.assertEqual(second.hard_gate, "cooldown")
        self.assertTrue(after.speak)

    def test_daily_cap(self):
        sg.DAILY_CAP = 2
        sg.COOLDOWN_SEC = 0
        first = self._decide(trigger(trace_id="a"), now=_local_ts(9))
        second = self._decide(trigger(trace_id="b"), now=_local_ts(10))
        third = self._decide(trigger(trace_id="c"), now=_local_ts(11))
        self.assertTrue(first.speak)
        self.assertTrue(second.speak)
        self.assertEqual(third.hard_gate, "daily_cap")

    def test_audit_and_journal(self):
        # 基线：test_relevance / test_risk_gate 等文件也会把 speak_gate.decision
        # 排进同一个全局日志队列，flush 时一起落库。断言只看「本用例新增的那条」，
        # 不再要求整张表为空（否则结果依赖测试执行顺序）。
        from app.agent_core import log_store
        # 队列为空时 flush 会直接返回，不会建表；先同步建好 schema，
        # 避免本用例单独运行时读到 "no such table: journal_events"。
        log_store._ensure_schema()
        log_store.flush(timeout=10)
        with sqlite3.connect(self.tmp_log, timeout=10) as conn:
            base = conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM journal_events").fetchone()[0]
        d = self._decide(trigger(trace_id="audit"))
        rows = sg.recent_decisions(10, "c1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], sg.SPEAK)
        self.assertEqual(rows[0]["trigger_kind"], "message")
        # 日志写入已异步化（避免阻塞事件循环），查库前必须先 flush 落库。
        self.assertTrue(log_store.flush(timeout=10), "日志队列未在 10s 内落库完成")
        with sqlite3.connect(self.tmp_log, timeout=10) as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM journal_events "
                "WHERE event='speak_gate.decision' AND id > ?", (base,)
            ).fetchone()[0]
        self.assertEqual(n, 1)
        self.assertGreater(d.id, 0)

    def test_build_prompt_contains_state_and_trigger(self):
        prompt = sg.build_llm_prompt(
            trigger(), sg.GateContext(chat_id="c1", salience=0.8),
            {"mood": {"valence": 0.6}})
        self.assertIn("valence", prompt)
        self.assertIn("message", prompt)
        self.assertIn("0.80", prompt)


if __name__ == "__main__":
    unittest.main()
