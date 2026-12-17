# -*- coding: utf-8 -*-
"""回归：环境缺失时集成用例登记 NOT_RUN，但其逻辑由 mock 单测覆盖。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot  # noqa: E402
from app.agent_core import embeddings  # noqa: E402
from tests import run_verified as rv  # noqa: E402


class TestEnvSkips(unittest.TestCase):
    def test_placeholder_key_is_not_configured(self) -> None:
        self.assertFalse(rv._key_configured("__NO_SUCH_KEY__"))
        with patch.dict("os.environ", {"X_KEY": "dummy"}):
            self.assertFalse(rv._key_configured("X_KEY"))
        with patch.dict("os.environ", {"X_KEY": "sk-real-key"}):
            self.assertTrue(rv._key_configured("X_KEY"))

    def test_cases_with_missing_env_are_not_run(self) -> None:
        cases = {c.name: c for c in rv.build_cases()}
        needed = ("embed_backend_active", "embed_paraphrase_recall",
                  "real_llm_intent_speaker_stats")
        for name in needed:
            with self.subTest(name=name):
                self.assertTrue(cases[name].skip_reason or rv.EMBED_AVAILABLE
                                or rv.MODEL_KEY_CONFIGURED)


class TestLLMIntentLogicWithMock(unittest.TestCase):
    """真实模型不可用时，用受控 JSON 验证同一段意图判定逻辑。"""

    def _respond(self, payload: str):
        return patch.object(reply_bot, "_langchain_text",
                            AsyncMock(return_value=payload))

    def test_speaker_stats(self) -> None:
        payload = ('{"intent":"speaker_stats","confidence":0.95,"slots":{},'
                   '"evidence":[{"quote":"今天谁发言最多","supports":"统计"}],'
                   '"plan":[],"next_action":"commit"}')
        with self._respond(payload):
            text = rv._real_llm_intent_speaker_stats()
        self.assertIn("intent=speaker_stats", text)
        self.assertIn("source=llm", text)

    def test_night_greeting_time_slot(self) -> None:
        payload = ('{"intent":"chitchat","confidence":0.95,'
                   '"slots":{"time_of_day":"night"},'
                   '"evidence":[{"quote":"夜幕轻垂","supports":"夜间意象"}],'
                   '"plan":[],"next_action":"commit"}')
        with self._respond(payload):
            text = rv._real_llm_intent_night_greeting()
        self.assertIn("time_of_day=night", text)

    def test_evidence_and_next_action(self) -> None:
        payload = ('{"intent":"speaker_stats","confidence":0.9,"slots":{},'
                   '"evidence":[{"quote":"今天谁发言最多","supports":"统计"}],'
                   '"plan":[],"next_action":"commit"}')
        with self._respond(payload):
            text = rv._real_llm_intent_has_evidence()
        self.assertIn("evidence=1", text)
        self.assertIn("next=commit", text)


class TestEmbeddingLogicWithMock(unittest.TestCase):
    def test_dept_conflict_reason_with_route_mock(self) -> None:
        with patch.object(rv.semantic_router, "route", return_value={
                "accepted": False, "reason": "dept_conflict", "intent": "whole_org"}):
            text = rv._route_dept_guard()
        self.assertIn("reason=dept_conflict", text)

    def test_paraphrase_recall_with_embedding_mock(self) -> None:
        from evals.dataset import PARAPHRASE_CASES

        def fake_route(q, **kwargs):
            case = next((c for c in PARAPHRASE_CASES if c["q"] == q), None)
            return {"accepted": True, "intent": (case or {}).get("intent", ""),
                    "backend": "local"}

        with patch.object(rv.semantic_router, "route", side_effect=fake_route):
            text = rv._embed_paraphrase_recall()
        self.assertIn(f"hits={len(PARAPHRASE_CASES)}/{len(PARAPHRASE_CASES)}", text)
        self.assertIn("'local'", text)

    def test_recovery_after_retry_with_local_backend(self) -> None:
        def fake_init():
            if embeddings._FAILED and time.time() - embeddings._FAILED_AT \
                    < embeddings.RETRY_INTERVAL:
                return "none"
            return "local"

        with patch.object(embeddings, "_init", side_effect=fake_init):
            text = rv._embedding_recovers()
        self.assertIn("after_fail=none", text)
        self.assertIn("after_retry=local", text)


if __name__ == "__main__":
    unittest.main()
