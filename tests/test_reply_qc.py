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
    def test_clean_answer_passes_all_checks(self) -> None:
        res = reply_qc.check_reply("你好，今天有什么可以帮你？", question="你好")
        self.assertTrue(res.ok)
        self.assertFalse(res.blocked)
        self.assertFalse(res.modified)
        self.assertEqual(len(res.checks), len(reply_qc.QC_CHECK_NAMES))
        self.assertIn("通过", res.summary)
        self.assertTrue(all(c["name"] in reply_qc.QC_CHECK_NAMES for c in res.checks))
        self.assertIn("link_count", res.metrics)
        self.assertFalse(res.metrics["refusal"])

    def test_generic_refusal_is_blocked_not_passed(self) -> None:
        """2026-12-29 t789c3d49：非空拒答不能当正常答案放行。"""
        res = reply_qc.check_reply("你好，我无法给到相关内容。")
        self.assertFalse(res.ok)
        self.assertTrue(res.blocked)
        self.assertIn("refusal", {i["category"] for i in res.issues})
        self.assertTrue(res.metrics["refusal"])
        self.assertIn("没有给出有效回答", res.answer)
        self.assertNotIn("无法给到相关内容", res.answer)

    def test_unsupported_link_is_warned_not_blocked(self) -> None:
        obs = [{"tool": "search_drive", "result": "文档：仓储"}]
        res = reply_qc.check_reply(
            "看这个 https://evil.example.com/doc", observations=obs)
        self.assertTrue(res.ok)
        self.assertFalse(res.blocked)
        count_issues = [i for i in res.issues if i["category"] == "link"]
        self.assertEqual(len(count_issues), 1)
        self.assertEqual(count_issues[0]["level"], "warn")
        self.assertEqual(res.metrics["unverified_link_count"], 1)
        self.assertGreaterEqual(res.metrics["warning_count"], 1)

    def test_generated_media_url_is_an_allowed_link_source(self) -> None:
        token = reply_qc.begin_turn_observations()
        try:
            url = ("https://aoss.example.com/image/"
                   "019f133a-3de9-796d-98fc-10c68658ec1e/a.png")
            reply_qc.record_media_url(url)
            reply_qc.record_tool_observation(
                "search_chat", {"keyword": "x"}, "群消息检索成功",
                {"ok": True, "tool": "search_chat"})
            res = reply_qc.check_reply(
                f"图来了：![图片]({url})", observations=None)
        finally:
            reply_qc.end_turn_observations(token)
        self.assertTrue(res.ok, res.issues)
        self.assertFalse(res.modified)
        self.assertEqual(res.metrics["link_count"], 1)
        self.assertEqual(res.metrics["unverified_link_count"], 0)

    def test_subtask_verification_emits_event_and_metrics(self) -> None:
        events: list[tuple[str, dict]] = []
        tokens = journal.set_context(trace_id="tqc-sub")
        try:
            with patch.object(journal, "emit",
                              lambda ev, **kw: events.append((ev, kw))):
                res = reply_qc.verify_subtask(
                    "群里没有他提到午饭的消息，查不到。", index=1, total=3,
                    question="问一下陈潘中午吃什么",
                    observations=[{"tool": "search_chat", "result": "无相关消息"}])
        finally:
            journal.reset_context(tokens)
        self.assertTrue(res.ok, res.issues)
        subs = [kw for ev, kw in events if ev == "reply.subtask.verified"]
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["index"], 1)
        self.assertEqual(subs[0]["total"], 3)
        self.assertIn("metrics", subs[0])

    def test_configured_product_link_is_allowed(self) -> None:
        from app.tools import product_links

        with patch.object(product_links, "configured_urls",
                          return_value={"https://lanhuapp.com/demo"}):
            res = reply_qc.check_reply(
                "蓝湖：https://lanhuapp.com/demo",
                observations=[{"tool": "search_drive", "result": "文档"}])
        self.assertTrue(res.ok, res.issues)
        self.assertFalse(res.modified)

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
        image_url = (
            "https://aoss.example.com/image/019f133a-3de9-796d-98fc-10c68658ec1e/a.png")
        lanhu_url = (
            "https://lanhuapp.com/web/#/item/project/product?tid=019f133a-315b-47cf-9b86-10c68658ec1e")
        obs = [{"tool": "search_drive",
                "result": f"文档：仓储\n{image_url}\n{lanhu_url}"}]
        text = f"![图片]({image_url})\n{lanhu_url}"
        res = reply_qc.check_reply(text, observations=obs)
        self.assertTrue(res.ok, res.issues)
        self.assertFalse(res.modified)
        self.assertEqual(res.answer, text)
        self.assertNotIn("提交号未核验", res.answer)
        self.assertNotIn("部分编号未在工具结果", res.answer)
        # 正文里的无依据提交号仍然要被隐去
        bad = reply_qc.check_reply(
            "提交 abcdef123456 已合并", observations=[{"tool": "search_drive", "result": "文档"}])
        self.assertTrue(bad.modified)
        self.assertIn("提交号未核验", bad.answer)
        self.assertNotIn("abcdef123456", bad.answer)

    def test_batch_send_dm_confirmation_count_is_not_blocked(self) -> None:
        """2026-12-29 t3199534e：批量私聊确认问句里的收件人数不是事实断言。"""
        from app.agent_core import pending_action

        q = pending_action.confirm_question({
            "tool": "send_dm", "chat_id": "cid-group", "sender": "邹京龙",
            "sender_id": "u1",
            "args": {"names": ["陈潘", "赖福彬", "叶智强", "梁家存", "段鹏"],
                     "text": "新年快乐"},
        })
        self.assertIn("共 5 人", q)
        self.assertTrue(pending_action.is_confirm_question(q))
        obs = [{"tool": "contacts",
                "result": "本群共 6 位成员（不含机器人）：邹京龙、赖福彬、陈潘、叶智强、梁家存、段鹏"}]
        res = reply_qc.check_reply(q, question="群里的每一个人进行私聊发一个新年快乐",
                                   observations=obs)
        self.assertTrue(res.ok, res.issues)
        self.assertFalse(res.blocked)
        self.assertFalse(res.modified)
        # 正常正文里的人数异常只提示、不拦截（避免误伤推导人数/子集口径）
        warn = reply_qc.check_reply("本群共 99 人。", observations=obs)
        self.assertTrue(warn.ok)
        self.assertFalse(warn.blocked)
        self.assertIn("count", {i["category"] for i in warn.issues})

    def test_person_count_must_match_evidence_or_question(self) -> None:
        obs = [{"tool": "contacts", "result": "查到「人力资源部」含子部门共 34 位成员"}]
        good = reply_qc.check_reply("人力资源部共 34 人。", observations=obs)
        self.assertTrue(good.ok, good.issues)
        bad = reply_qc.check_reply("人力资源部共 99 人。", observations=obs)
        self.assertTrue(bad.ok)
        self.assertFalse(bad.blocked)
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
            self.assertTrue(bad.ok)
            self.assertFalse(bad.blocked)
            self.assertIn("count", {i["category"] for i in bad.issues})
        finally:
            reply_qc.end_turn_observations(token)
        self.assertEqual(reply_qc.get_turn_observations(), [])


if __name__ == "__main__":
    unittest.main()
