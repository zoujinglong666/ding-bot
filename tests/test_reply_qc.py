# -*- coding: utf-8 -*-
"""回复质检黄金：发送前统一事实/数量/内部标记校验 + 校验事件观测。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import journal, reply_qc  # noqa: E402
from app.agent_core.turn import Turn, compose_turn  # noqa: E402


class TestReplyQC(unittest.TestCase):
    def test_clean_answer_passes_five_checks(self) -> None:
        res = reply_qc.check_reply("你好，今天有什么可以帮你？", question="你好")
        self.assertTrue(res.ok)
        self.assertFalse(res.blocked)
        self.assertFalse(res.modified)
        self.assertEqual(len(res.checks), 5)
        self.assertIn("通过", res.summary)
        self.assertTrue(all(c["name"] in reply_qc.QC_CHECK_NAMES for c in res.checks))

    def test_internal_marker_is_blocked(self) -> None:
        res = reply_qc.check_reply('[TOOL] contacts {"scope":"search"}',
                                   question="查人")
        self.assertFalse(res.ok)
        self.assertTrue(res.blocked)
        self.assertNotIn("[TOOL]", res.answer)
        self.assertIn("没有通过质检", res.answer)
        cats = {i["category"] for i in res.issues}
        self.assertIn("internal_marker", cats)

    def test_fact_claim_without_evidence_is_blocked(self) -> None:
        obs = [{"tool": "contacts", "result": "姓名：张三\n职位：工程师"}]
        bad = reply_qc.check_reply("姓名：李四\n职位：工程师", observations=obs)
        self.assertFalse(bad.ok)
        self.assertTrue(bad.blocked)
        self.assertIn("fact", {i["category"] for i in bad.issues})
        good = reply_qc.check_reply("张三的职位是工程师。", observations=obs)
        self.assertTrue(good.ok, good.issues)

    def test_unsupported_citation_is_redacted_not_blocked(self) -> None:
        obs = [{"tool": "search_drive", "result": "文档内容：报销制度"}]
        res = reply_qc.check_reply("详见 E9 的证据", observations=obs)
        self.assertTrue(res.ok)
        self.assertTrue(res.modified)
        self.assertNotIn("E9", res.answer)
        self.assertIn("citation", {i["category"] for i in res.issues})

    def test_url_ids_are_not_treated_as_commit_hashes(self) -> None:
        """2026-12-29 tbad2a689：图片/蓝湖 URL 里的十六进制 ID 不得被脱敏改坏。"""
        obs = [{"tool": "search_drive", "result": "文档：仓储"}]
        text = (
            "![图片](https://aoss.example.com/image/019f133a-3de9-796d-98fc-10c68658ec1e/a.png)\n"
            "https://lanhuapp.com/web/#/item/project/product?tid=019f133a-315b-47cf-9b86-10c68658ec1e"
        )
        res = reply_qc.check_reply(text, observations=obs)
        self.assertTrue(res.ok, res.issues)
        self.assertFalse(res.modified)
        self.assertEqual(res.answer, text)
        self.assertNotIn("提交号未核验", res.answer)
        self.assertNotIn("部分编号未在工具结果", res.answer)
        # 正文里的无依据提交号仍然要被隐去
        bad = reply_qc.check_reply("提交 abcdef123456 已合并", observations=obs)
        self.assertTrue(bad.modified)
        self.assertIn("提交号未核验", bad.answer)
        self.assertNotIn("abcdef123456", bad.answer)

    def test_person_count_must_match_evidence_or_question(self) -> None:
        obs = [{"tool": "contacts", "result": "查到「人力资源部」含子部门共 34 位成员"}]
        good = reply_qc.check_reply("人力资源部共 34 人。", observations=obs)
        self.assertTrue(good.ok, good.issues)
        bad = reply_qc.check_reply("人力资源部共 99 人。", observations=obs)
        self.assertFalse(bad.ok)
        self.assertIn("count", {i["category"] for i in bad.issues})
        echo = reply_qc.check_reply("这 2 人分别是张三、李四。", question="这 2 人是谁",
                                    observations=[{"tool": "contacts", "result": "张三、李四"}])
        self.assertTrue(echo.ok, echo.issues)

    def test_compose_turn_blocks_bad_text_and_emits_verify_events(self) -> None:
        events: list[tuple[str, dict]] = []
        sent: list[str] = []

        async def fake_send(_cid: str, text: str) -> bool:
            sent.append(text)
            return True

        tokens = journal.set_context(trace_id="tqc")
        try:
            with patch.object(journal, "emit",
                              lambda ev, **kw: events.append((ev, kw))):
                ok = asyncio.run(compose_turn(
                    Turn("cid", "张三", "u1", "查人", '[TOOL] contacts {"x":1}', "REPLY"),
                    send=fake_send, record=None, notice=lambda x: x,
                    safe_log=lambda _a, b: b, display_name=lambda a, _b: a))
        finally:
            journal.reset_context(tokens)
        self.assertTrue(ok)
        self.assertEqual(len(sent), 1)
        self.assertNotIn("[TOOL]", sent[0])
        self.assertIn("没有通过质检", sent[0])
        names = [e for e, _ in events]
        self.assertIn("reply.verify.started", names)
        self.assertIn("reply.verify.completed", names)
        completed = [kw for e, kw in events if e == "reply.verify.completed"][0]
        self.assertFalse(completed["ok"])
        self.assertTrue(completed["blocked"])
        self.assertTrue(any(i["category"] == "internal_marker" for i in completed["issues"]))

    def test_dashboard_localizes_reply_verify_events(self) -> None:
        from evals import answer_dashboard as d

        self.assertEqual(d._EVENT_TITLES["reply.verify.started"], "回复事实校验开始")
        self.assertEqual(d._EVENT_TITLES["reply.verify.completed"], "回复事实校验完成")
        started = d._event_summary("reply.verify.started", {
            "checks": ["非空检查", "事实断言校验"], "answer_len": 12, "observations": 1})
        self.assertIn("校验项目：非空检查、事实断言校验", started)
        completed = d._event_summary("reply.verify.completed", {
            "summary": "通过：5 项通过", "latency_ms": 2, "issues": []})
        self.assertIn("结论：通过", completed)
        self.assertIn("2毫秒", completed)
        self.assertEqual(d._event_status("reply.verify.completed", {"ok": False}), "error")
        self.assertEqual(d._event_status("reply.verify.completed", {"ok": True, "issues": [{}]}), "warn")
        self.assertEqual(d._event_status("reply.verify.completed", {"ok": True, "issues": []}), "ok")

    def test_turn_observations_are_recorded_for_qc(self) -> None:
        token = reply_qc.begin_turn_observations()
        try:
            reply_qc.record_tool_observation(
                "contacts", {"dept": "人力资源部"}, "含子部门共 34 位成员",
                {"ok": True, "tool": "contacts"})
            obs = reply_qc.get_turn_observations()
            self.assertEqual(len(obs), 1)
            res = reply_qc.check_reply("人力资源部共 34 人。", observations=None)
            self.assertTrue(res.ok, res.issues)
            bad = reply_qc.check_reply("人力资源部共 88 人。", observations=None)
            self.assertFalse(bad.ok)
        finally:
            reply_qc.end_turn_observations(token)
        self.assertEqual(reply_qc.get_turn_observations(), [])


if __name__ == "__main__":
    unittest.main()
