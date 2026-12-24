# -*- coding: utf-8 -*-
"""回放器（record / replay / diff）：把「一轮对话」变成可重放、可差分的数据。

为什么要有它
------------
`reply_bot._handle_event_impl` 是 600 行、100+ 分支的控制流，任何「抽取 Turn / 收敛发送」
的重构都无法靠 review 证明等价。回放器把真实回合的**不确定性边界**（模型、工具、发送、
向量路由）录成 Cassette，重放时原样注入，于是同一份输入跑两遍必须产出同一份输出。

守四件事：
1) 录音（recorder）只包住边界函数，不改业务控制流；卸载后必须恢复原函数；
2) 放音（player）按种类回放，绝不联网、绝不真的发消息；
3) 录音里没有的调用**不能静默通过**，必须作为 unmatched 上报（宁可失败，不可假装）；
4) 差分（diff）能指出「答案变了 / 发送条数变了 / 工具调用变了」。

历史日志审计（audit）另守两条不变量：
- I1：一轮对话最多一条 `turn.answered`；
- I6：系统发出的确认问句，必须伴随同 trace 的 `write.pending`——
  2026-12-16 事故就是「问了确认，却没有挂起动作」。
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.agent_core.replay as replay  # noqa: E402
from app.agent_core.replay import audit, cassette, diff, player, recorder, runner  # noqa: E402
from app.agent_core.replay.findings import Finding  # noqa: E402


# ---------------------------------------------------------------- 录音/放音夹具
def _model_response(content: str, *, model: str = "fake-model") -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content=content, tool_calls=None, model_extra={}))],
        model=model,
    )


INTENT_JSON = json.dumps({
    "intent": "chitchat", "confidence": 0.9, "slots": {},
    "next_action": "commit",
    "evidence": [{"quote": "你好", "supports": "打招呼"}],
}, ensure_ascii=False)

ROUTE_REJECT = {
    "intent": None, "score": 0.0, "margin": 0.0, "accepted": False,
    "candidates": [], "matched_example": "", "reason": "not_whitelisted",
    "backend": "ngram", "neg_margin": 0.0,
}


def _synthetic_cassette(answer: str = "你好呀，有什么可以帮你的？") -> cassette.Cassette:
    """一条私聊「你好」回合的录音：turn → route → 意图模型 → 回答模型 → 发送。"""
    cas = cassette.Cassette(meta={"note": "synthetic"})
    cas.add("turn", request={"chat_id": "cid-replay-1", "sender": "回放测试",
                             "sender_id": "u-replay",
                             "question": "你好", "message_id": "m-replay-1"},
            response={})
    cas.add("route", request={"question": "你好"}, response=ROUTE_REJECT)
    cas.add("model", request={"purpose": "intent", "messages": 2}, response={"content": INTENT_JSON})
    cas.add("model", request={"purpose": "answer", "messages": 2}, response={"content": answer})
    cas.add("send", request={"chat_id": "cid-replay-1", "text": answer}, response={"ok": True})
    return cas


class CassetteTest(unittest.TestCase):
    def test_roundtrip_keeps_entries_and_kinds(self):
        cas = _synthetic_cassette()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.jsonl"
            cas.save(path)
            loaded = cassette.Cassette.load(path)
        self.assertEqual([e.kind for e in loaded.entries], [e.kind for e in cas.entries])
        self.assertEqual([e.seq for e in loaded.entries], list(range(len(cas.entries))))
        self.assertEqual(len(loaded.of("model")), 2)
        self.assertEqual(len(loaded.turns()), 1)
        self.assertEqual(loaded.turns()[0].request["question"], "你好")

    def test_save_is_utf8_and_one_entry_per_line(self):
        cas = _synthetic_cassette()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.jsonl"
            cas.save(path)
            raw = path.read_text(encoding="utf-8")
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        # 首行是 _meta（schema/meta），其余一行一条记录
        self.assertEqual(len(lines), len(cas.entries) + 1)
        self.assertEqual(json.loads(lines[0])["kind"], "_meta")
        self.assertIn("你好", raw)


class RecorderTest(unittest.TestCase):
    """recorder 只包边界函数：调用一次记一条，卸载后恢复原函数。"""

    def test_model_seam_recorded_and_restored(self):
        from app.integrations import model_gateway

        original = model_gateway._Completions.create

        async def fake_create(self, *, model=None, messages=None, **kwargs):
            return _model_response("录制到的回答")

        model_gateway._Completions.create = fake_create
        try:
            cas = cassette.Cassette()
            rec = recorder.Recorder(cas, purpose="answer").install()
            try:
                client = model_gateway.ModelClient(primary=None)
                client.primary = object()
                out = asyncio.run(client.chat.completions.create(
                    model="fake-model", messages=[{"role": "user", "content": "hi"}]))
            finally:
                rec.close()
            self.assertEqual(out.choices[0].message.content, "录制到的回答")
            self.assertIs(model_gateway._Completions.create, fake_create)
            entries = cas.of("model")
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].response["content"], "录制到的回答")
        finally:
            model_gateway._Completions.create = original

    def test_send_seam_records_text_and_chat(self):
        from app.runtime import reply_bot

        original = reply_bot.send_reply

        async def fake_send(chat_id, text):
            return True

        reply_bot.send_reply = fake_send
        try:
            cas = cassette.Cassette()
            rec = recorder.Recorder(cas).install()
            try:
                asyncio.run(reply_bot.send_reply("cid-x", "发出去的内容"))
            finally:
                rec.close()
        finally:
            reply_bot.send_reply = original
        sends = cas.of("send")
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0].request["text"], "发出去的内容")
        self.assertEqual(sends[0].request["chat_id"], "cid-x")

    def test_tool_seam_records_structured_result(self):
        from app.runtime import reply_bot

        original = reply_bot._run_tool_impl

        async def fake_tool(name, raw_args, ctx, timeout=None, confirmed=False):
            return "工具回喂文本", {"ok": True, "tool": name, "subject": "某人"}

        reply_bot._run_tool_impl = fake_tool
        try:
            cas = cassette.Cassette()
            rec = recorder.Recorder(cas).install()
            try:
                asyncio.run(reply_bot.run_tool_structured(
                    "find_person", {"name": "某人"}, {"chat_id": "cid-x"}))
            finally:
                rec.close()
        finally:
            reply_bot._run_tool_impl = original
        tools = cas.of("tool")
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0].request["tool"], "find_person")
        self.assertEqual(tools[0].response["structured"]["subject"], "某人")


class ReplayTurnTest(unittest.TestCase):
    """同一份录音重放两遍：发送内容与条数必须完全一致。"""

    def setUp(self):
        from app.runtime import dm_entry
        dm_entry.register("cid-replay-1", "u-replay")

    def test_single_send_and_deterministic(self):
        cas = _synthetic_cassette()
        turn = cas.turns()[0]
        first = asyncio.run(runner.replay_turn(cas, turn))
        second = asyncio.run(runner.replay_turn(cas, turn))
        self.assertEqual(first.sends, second.sends)
        self.assertEqual(len(first.sends), 1)
        self.assertEqual(first.sends[0]["text"], "你好呀，有什么可以帮你的？")
        self.assertEqual(first.unmatched, [])
        self.assertEqual(first.error, "")

    def test_seams_are_restored_after_replay(self):
        from app.runtime import reply_bot
        original = reply_bot.send_reply
        cas = _synthetic_cassette()
        asyncio.run(runner.replay_turn(cas, cas.turns()[0]))
        self.assertIs(reply_bot.send_reply, original)

    def test_unrecorded_model_call_is_reported_not_silent(self):
        cas = _synthetic_cassette()
        # 把两次模型录音删掉：管线仍会调用模型，但录音里没有
        cas.entries = [e for e in cas.entries if e.kind != "model"]
        out = asyncio.run(runner.replay_turn(cas, cas.turns()[0]))
        self.assertTrue(any(u["kind"] == "model" for u in out.unmatched),
                        f"未录音的模型调用必须上报: {out.unmatched}")

    def test_diff_detects_answer_change(self):
        cas = _synthetic_cassette()
        turn = cas.turns()[0]
        baseline = asyncio.run(runner.replay_turn(cas, turn))
        changed = _synthetic_cassette(answer="换了一个答案")
        candidate = asyncio.run(runner.replay_turn(changed, changed.turns()[0]))
        findings = diff.diff_outcomes(baseline, candidate)
        self.assertTrue(diff.has_blocking(findings))
        self.assertIn("answer", " ".join(f.code for f in findings))

    def test_diff_passes_identical_outcomes(self):
        cas = _synthetic_cassette()
        turn = cas.turns()[0]
        a = asyncio.run(runner.replay_turn(cas, turn))
        b = asyncio.run(runner.replay_turn(cas, turn))
        self.assertEqual(diff.diff_outcomes(a, b), [])

    def test_recorded_error_keeps_original_type(self):
        """录制时模型抛什么异常，回放就要抛回同一种类。

        否则失败原因会被改写成 RuntimeError，`_model_error_brief` 于是给出
        「模型调用失败（RuntimeError）」，与用户当时看到的「模型连接中断」不一致，
        还会污染下一轮 history，让回放自己漂移。
        """
        from app.integrations import model_gateway

        cas = cassette.Cassette()
        cas.add("model",
                request={"model": "fake", "messages": [{"role": "user", "content": "hi"}]},
                response={"error": "ConnectionError: connection reset"})
        with player.Player(cas).install():
            with self.assertRaises(ConnectionError):
                asyncio.run(model_gateway._Completions.create(
                    None, model="fake", messages=[{"role": "user", "content": "hi"}]))

    def test_recorded_sends_belong_to_their_own_turn(self):
        """turn 边界是在回合**结束时**录的，所以本回合的发送排在 turn 记录之前。

        窗口取 (上一个 turn, 本 turn)：取反方向会把下一回合的发送算到本回合头上。
        """
        cas = cassette.Cassette()
        cas.add("send", request={"chat_id": "cid-a", "text": "第一轮"}, response={})
        cas.add("turn", request={"chat_id": "cid-a", "question": "问一"}, response={})
        cas.add("send", request={"chat_id": "cid-a", "text": "第二轮"}, response={})
        cas.add("turn", request={"chat_id": "cid-a", "question": "问二"}, response={})
        first, second = cas.turns()
        self.assertEqual([s["text"] for s in runner._recorded_sends(cas, first)], ["第一轮"])
        self.assertEqual([s["text"] for s in runner._recorded_sends(cas, second)], ["第二轮"])


class RecordThenReplayTest(unittest.TestCase):
    """端到端：先录一条真实回合（假网关），再用录音回放，产出必须一致。"""

    def setUp(self):
        from app.runtime import dm_entry
        dm_entry.register("cid-replay-2", "u-replay-2")

    def test_recorded_turn_replays_identically(self):
        from app.integrations import model_gateway
        from app.runtime import reply_bot

        original_create = model_gateway._Completions.create
        original_send = reply_bot.send_reply
        answers = iter([INTENT_JSON, "录制时生成的回答"])
        sent: list[tuple[str, str]] = []

        async def fake_create(self, *, model=None, messages=None, **kwargs):
            return _model_response(next(answers))

        async def fake_send(chat_id, text):
            sent.append((chat_id, text))
            return True

        model_gateway._Completions.create = fake_create
        reply_bot.send_reply = fake_send
        try:
            cas = cassette.Cassette()
            with recorder.Recorder(cas).install():
                evt = {
                    "conversation_id": "cid-replay-2",
                    "sender": "回放测试二",
                    "sender_open_dingtalk_id": "u-replay-2",
                    "msgtype": "text",
                    "text": {"content": "你好"},
                    "message_id": "m-replay-2",
                }
                asyncio.run(reply_bot.handle_event(evt, "你好"))
        finally:
            model_gateway._Completions.create = original_create
            reply_bot.send_reply = original_send

        self.assertEqual(sent, [("cid-replay-2", "录制时生成的回答")])
        self.assertEqual(len(cas.turns()), 1)
        replayed = asyncio.run(runner.replay_turn(cas, cas.turns()[0]))
        self.assertEqual(replayed.sends, [{"chat_id": "cid-replay-2",
                                           "text": "录制时生成的回答"}])
        self.assertEqual(replayed.unmatched, [])


class AuditTest(unittest.TestCase):
    """历史日志审计：确认问句必须有挂起动作；一轮只能一条答复。"""

    # 2026-12-16 事故原话（模型自己学着说「确认要…吗？」，系统里没有挂起动作）
    INCIDENT_ANSWER = "邹京龙，确认要在当前群艾特所有人并发送“新年快乐”吗？"

    def _events(self, answer: str, *, pending: bool = False,
                extra_events: list[str] | None = None) -> list[dict]:
        events = [
            {"event": "turn.started", "payload": {"source": "dingtalk_group"}},
            {"event": "intent.decided", "payload": {"decision": {"intent": "action"}}},
        ]
        if pending:
            events.append({"event": "write.pending", "payload": {"tool": "send_group_message",
                                                                 "status": "parked"}})
        events.append({"event": "turn.answered",
                       "payload": {"question": "艾特所有人说新年快乐",
                                   "answer": answer, "intent": "action",
                                   "model_error": ""}})
        events.append({"event": "turn.completed",
                       "payload": {"intent": "action", "tools": [], "error": "",
                                   "latency_ms": 100}})
        for name in extra_events or []:
            events.append({"event": name, "payload": {}})
        return events

    def test_incident_answer_without_pending_is_flagged(self):
        """事故原话不带「回复确认」提示，也必须被识别成确认问句。"""
        findings = audit.audit_trace(self._events(self.INCIDENT_ANSWER))
        self.assertTrue(any(f.code == "confirmation_without_pending" for f in findings),
                        f"必须拦住无挂起的确认问句: {findings}")

    def test_confirmation_answer_without_pending_is_flagged(self):
        answer = "确认要在本群艾特所有人发送「新年快乐」吗？\n回复「确认」执行，回复「取消」放弃"
        findings = audit.audit_trace(self._events(answer))
        self.assertTrue(any(f.code == "confirmation_without_pending" for f in findings),
                        f"必须拦住无挂起的确认问句: {findings}")

    def test_confirmation_answer_with_pending_is_clean(self):
        findings = audit.audit_trace(self._events(self.INCIDENT_ANSWER, pending=True))
        self.assertFalse(any(f.code == "confirmation_without_pending" for f in findings))

    def test_mentioning_confirmation_without_asking_is_not_flagged(self):
        """只是解释规则（不是问句）时不能误报。"""
        answer = "如果你确认要发送，我会先挂起动作再等你回复。"
        findings = audit.audit_trace(self._events(answer))
        self.assertFalse(any(f.code == "confirmation_without_pending" for f in findings))

    def test_ack_dead_end_is_reported(self):
        """事故第二段：「确认」→「现在没有待确认的操作」是承诺没落状态的最终症状。"""
        answer = ("现在没有待确认的操作（可能已经执行过，或者超过 "
                  "10 分钟失效了）。")
        findings = audit.audit_trace(self._events(answer))
        self.assertTrue(any(f.code == "ack_without_pending" for f in findings),
                        f"必须报出确认落空: {findings}")

    def test_double_answer_is_flagged(self):
        events = self._events("只有一条正常的回答")
        events.insert(len(events) - 1, {"event": "turn.answered",
                                        "payload": {"question": "q", "answer": "第二条",
                                                    "intent": "general", "model_error": ""}})
        findings = audit.audit_trace(events)
        self.assertTrue(any(f.code == "multiple_answers" for f in findings))

    def test_turn_without_answer_is_flagged(self):
        events = [
            {"event": "turn.started", "payload": {}},
            {"event": "turn.completed",
             "payload": {"intent": "general", "tools": [], "error": "", "latency_ms": 10}},
        ]
        findings = audit.audit_trace(events)
        self.assertTrue(any(f.code == "turn_without_answer" for f in findings))

    def test_clean_turn_has_no_blocking_findings(self):
        findings = audit.audit_trace(self._events("正常回答"))
        self.assertEqual([f for f in findings if f.severity == "blocking"], [])


class PackageTest(unittest.TestCase):
    def test_public_api(self):
        for name in ("Cassette", "Recorder", "Player", "replay_turn", "diff_outcomes",
                     "audit_trace"):
            self.assertTrue(hasattr(replay, name), name)

    def test_finding_shape(self):
        f = Finding("answer_changed", "blocking", "答案变了")
        self.assertEqual((f.code, f.severity), ("answer_changed", "blocking"))
        self.assertIn("答案", f.detail)


if __name__ == "__main__":
    unittest.main()
