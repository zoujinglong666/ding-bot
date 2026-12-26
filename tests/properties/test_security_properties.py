# -*- coding: utf-8 -*-
"""属性测试（第一批）：安全 / 权限 / 意图语义 / 信任边界。

每个属性都对应一个已修复 bug；Hypothesis 会缩小反例到最小输入。
"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import directory_tools as dt  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core import confidence, web_fetch as wf  # noqa: E402
from app.agent_core.intent_exemplars import (  # noqa: E402
    ALLOWED_INTENTS, INTENT_EXEMPLARS, INTENT_HINTS,
)
from app.agent_core.intent_layer import _infer_scope  # noqa: E402
from app.intent.agent_intent import ABSTAIN_INTENT, INTENT_TOOLS, mark_abstain  # noqa: E402

MAX = 25
NON_GLOBAL = [
    "127.0.0.1", "10.0.0.1", "172.16.5.4", "192.168.1.1", "169.254.169.254",
    "0.0.0.0", "100.64.0.1", "192.0.0.1", "198.18.0.1", "224.0.0.1",
    "240.0.0.1", "255.255.255.255", "::1", "fc00::1", "fe80::1",
]


class TestSSRFProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.sampled_from(NON_GLOBAL))
    def test_private_literal_always_rejected(self, host: str) -> None:
        # IPv6 字面量必须带方括号，否则 urlparse 会把冒号当端口分隔符。
        url = f"http://[{host}]/x" if ":" in host else f"http://{host}/x"
        _, err = asyncio.run(wf.assert_public_url(url))
        self.assertTrue(err, f"私网地址 {host} 未被拒绝")

    @settings(deadline=None)
    @given(st.sampled_from(NON_GLOBAL), st.booleans())
    def test_mixed_dns_always_rejected(self, private: str, private_first: bool) -> None:
        addr = lambda a: (2, 1, 6, "", (a, 0))  # noqa: E731
        infos = ([addr(private), addr("1.1.1.1")] if private_first
                 else [addr("1.1.1.1"), addr(private)])
        with patch.object(wf.socket, "getaddrinfo", return_value=infos):
            _, err = asyncio.run(wf.assert_public_url("http://evil.example/x"))
        self.assertIn("私网", err)


class TestPrivacyProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.text(alphabet="xyzABC123@.", min_size=3, max_size=16),
           st.text(alphabet="9876543210", min_size=3, max_size=10),
           st.text(alphabet="u_ABCD123", min_size=3, max_size=12))
    def test_private_profile_fields_never_leave_group(self, email: str,
                                                      job: str, uid: str) -> None:
        people = [{"name": "张三"}]
        profiles = {"张三": {"orgTitle": "工程师", "depts": [{"deptName": "开发组"}],
                             "orgAuthEmail": email, "jobNumber": job, "orgUserId": uid}}
        out = "\n".join(dt._format_contact_lines(people, profiles, include_private=False))
        for secret in (email, job, uid):
            self.assertNotIn(secret, out)
        for label in ("邮箱", "工号", "userId"):
            self.assertNotIn(label, out)

    @settings(deadline=None)
    @given(st.sampled_from(["张三", "张三（研发）", "李四", "随便", "智能小助手"]),
           st.sampled_from(["oid1", "oid2", ""]))
    def test_recall_owner_and_robot_filtered(self, name: str, uid: str) -> None:
        with patch.object(rb, "OWNER_NAMES", ["张三"]), \
                patch.object(rb, "OWNER_IDS", ["oid1"]), \
                patch.object(rb, "ROBOT_NAME", "智能小助手"):
            notified = rb._should_notify_recall({"recaller": name, "recallerId": uid})
        owner = name.startswith("张三") or uid == "oid1" or name == "智能小助手"
        self.assertEqual(notified, not owner)


class TestAbstainProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.sampled_from(["fallback", "rule-fallback", "rate-limit", "llm", "vector"]),
           st.sampled_from(["general", "leader", "speaker_stats"]))
    def test_only_untrusted_general_becomes_abstain(self, source: str, intent: str) -> None:
        out = mark_abstain({"intent": intent, "source": source, "confidence": 0.5})
        trusted = source.startswith(("llm", "vector"))
        if intent == "general" and not trusted:
            self.assertEqual(out["intent"], ABSTAIN_INTENT)
            self.assertTrue(out["need_clarify"])
        else:
            self.assertEqual(out["intent"], intent)


class TestConfidenceProperties(unittest.TestCase):
    @staticmethod
    def _result(score: float, evidence: bool) -> dict:
        return {"source": "llm", "confidence": score,
                "evidence": [{"quote": "x", "supports": "y"}] if evidence else [],
                "competing_intents": [], "ambiguity": {"type": "none"},
                "next_action": "commit", "slots": {}, "plan": []}

    @settings(deadline=None)
    @given(st.floats(min_value=0.0, max_value=1.0, allow_nan=False))
    def test_score_bounded_and_evidence_monotonic(self, score: float) -> None:
        weak = confidence.calibrate(self._result(score, False))
        strong = confidence.calibrate(self._result(score, True))
        for out in (weak, strong):
            self.assertGreaterEqual(out["score"], 0.0)
            self.assertLessEqual(out["score"], 1.0)
            self.assertEqual(out["band"],
                             "high" if out["score"] >= 0.85
                             else "mid" if out["score"] >= 0.6 else "low")
        self.assertLessEqual(weak["score"], strong["score"])

    @settings(deadline=None)
    @given(st.integers(min_value=0, max_value=3), st.booleans())
    def test_weak_competing_observation_only(self, weak: int,
                                             actionable: bool) -> None:
        """置信度校准是纯观测：只给 score/band/reasons/candidates，不产出澄清决策。"""
        result = self._result(0.8, True)
        result["competing_intents"] = [
            {"intent": f"i{n}", "why_rejected": ""} for n in range(weak)]
        if actionable:
            result["slots"] = {"action": "query"}
            result["plan"] = [{"step": 1, "action": "probe_data", "purpose": "x"}]
        out = confidence.calibrate(result)
        self.assertEqual(set(out), {"score", "band", "reasons", "candidates"})
        self.assertAlmostEqual(out["score"], 0.8)
        self.assertEqual(out["band"], "mid")
        self.assertEqual(out["candidates"], [f"i{n}" for n in range(weak)])
        if actionable:
            self.assertIn("actionable_plan", out["reasons"])
        else:
            self.assertNotIn("actionable_plan", out["reasons"])


class TestPromptTrimProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.sampled_from(sorted(ALLOWED_INTENTS)), st.booleans())
    def test_prompt_uses_permission_catalog(self, intent: str, admin: bool) -> None:
        """意图 prompt 展示的工具只由权限与工具契约决定，不按规则初判收窄。"""
        question = INTENT_EXEMPLARS[intent][0] + "（属性测试）"
        seen: dict[str, str] = {}

        async def fake_text(role, *, system=None, user=None, **kwargs):
            seen["user"] = user or ""
            return '{"intent":"general","confidence":0.5,"slots":{},"plan":[]}'

        with patch.object(rb, "_langchain_text", AsyncMock(side_effect=fake_text)), \
                patch.object(rb, "_model_blocked", return_value=False):
            asyncio.run(rb.classify_intent_llm(
                question, "sender", f"oid-{time.time_ns()}",
                is_admin_user=admin))
        marker = "可用工具（probe_data / commit 时写进 plan[].input.tool）：\n"
        section = seen["user"].split(marker, 1)[1].split("\n\n# constraints", 1)[0]
        # 工具行格式：`- name(param?, ...)：说明`（参数说明从 TOOL_REGISTRY 派生）
        listed = {
            line.strip()[2:].split("(", 1)[0].strip()
            for line in section.splitlines()
            if line.strip().startswith("- ")
        }
        expect = rb._intent_prompt_tools(None, question, is_admin_user=admin)
        self.assertEqual(listed, expect)
        self.assertEqual(
            expect, rb._open_semantics_tools(admin) & set(rb.TOOL_REGISTRY))
        self.assertFalse(listed & set(rb.WRITE_TOOLS))
        if admin:
            self.assertIn("search_drive", listed)
        else:
            self.assertFalse(listed & set(rb.OWNER_ONLY_TOOLS))


class TestIntentRegistryProperties(unittest.TestCase):
    @settings(deadline=None)
    @given(st.sampled_from(sorted(ALLOWED_INTENTS)))
    def test_every_intent_has_examples_hint_and_known_tools(self, intent: str) -> None:
        self.assertGreaterEqual(len(INTENT_EXEMPLARS[intent]), 2)
        self.assertTrue(INTENT_HINTS[intent].strip())
        self.assertLessEqual(INTENT_TOOLS.get(intent, set()), set(rb.TOOL_REGISTRY))

    @settings(deadline=None)
    @given(st.sampled_from(["", "帮我查一下", "请告诉我", "我们"]),
           st.sampled_from(["有多少人", "几个人", "人数是多少", "有谁"]))
    def test_bare_org_scope_always_org(self, prefix: str, suffix: str) -> None:
        q = f"{prefix}公司{suffix}"
        self.assertEqual(_infer_scope(q, "general", "", ""), "org")


if __name__ == "__main__":
    unittest.main()
