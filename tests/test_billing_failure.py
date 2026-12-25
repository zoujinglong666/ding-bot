# -*- coding: utf-8 -*-
"""2026-12-25 黄金：模型账户余额不足（402）必须明确告知 + 账户级熔断。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.pipeline import degrade  # noqa: E402
from app.runtime import reply_bot  # noqa: E402


class BillingError(Exception):
    pass


def _billing_exc() -> BillingError:
    return BillingError(
        "Error code: 402 - {'code': 30001, 'message': "
        "'Sorry, your account balance is insufficient', 'data': None}")


class TestBillingFailure(unittest.TestCase):
    def test_classified_as_billing_not_generic(self) -> None:
        exc = _billing_exc()
        self.assertTrue(degrade.is_billing_error(exc))
        self.assertFalse(degrade.is_rate_limit(exc))
        self.assertEqual(degrade.model_error_brief(exc), "模型服务账户余额不足（402）")
        out = degrade.decide_failure(exc)
        self.assertEqual(out.answer, degrade.BILLING_ANSWER)
        self.assertEqual(out.reason, "billing")
        self.assertIn("LLM_API_KEY", out.answer)

    def test_non_billing_api_error_stays_generic(self) -> None:
        exc = BillingError("Error code: 500 - internal error")
        self.assertFalse(degrade.is_billing_error(exc))
        out = degrade.decide_failure(exc)
        self.assertNotEqual(out.answer, degrade.BILLING_ANSWER)

    def test_note_model_error_sets_global_billing_cooldown(self) -> None:
        old_until = reply_bot._model_block_until
        try:
            reply_bot._model_block_until = 0.0
            reply_bot._note_model_error(_billing_exc(), chat_id="cid-1")
            self.assertTrue(reply_bot._model_blocked(""))
            self.assertTrue(reply_bot._model_blocked("cid-1"))
            self.assertGreaterEqual(reply_bot._model_block_until,
                                    time.time() + reply_bot.MODEL_BILLING_COOLDOWN - 5)
            # 熔断期间不重复打模型、固定命令答复仍带余额不足说明
            self.assertIn("余额不足", reply_bot._with_model_error_notice("构建成功"))
        finally:
            reply_bot._model_block_until = old_until


if __name__ == "__main__":
    unittest.main()
