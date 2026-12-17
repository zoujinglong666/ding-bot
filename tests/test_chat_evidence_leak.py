# -*- coding: utf-8 -*-
"""回归：群聊检索工具原文（带 messageId）不得泄漏到群回复。"""
import unittest

from app.tools.tool_evidence import _enforce_chat_evidence, strip_leaked_chat_evidence

RAW_LINES = (
    "- 时间：2026-12-04 16:17:58｜发言人：张三｜原文：小助手你找到文档11月绩效发我｜messageId：msg7hvC=="
    "\n- 时间：2026-12-04 16:00:40｜发言人：智能小助手｜原文：我看看哈｜messageId：msggvmh=="
)


class ChatEvidenceLeakTest(unittest.TestCase):
    def test_strip_leaked_lines(self):
        answer = "我查到绩效文档在钉盘，链接如下：xxx。" + RAW_LINES
        cleaned = strip_leaked_chat_evidence(answer)
        self.assertIn("绩效文档在钉盘", cleaned)
        self.assertNotIn("messageId", cleaned)
        self.assertNotIn("发言人", cleaned)

    def test_strip_leaked_block(self):
        answer = (
            "仓库蓝湖链接是 xxx。\n\n【消息原文】\n"
            + RAW_LINES.replace("\n", "\n")
            + "\n【其他】正常内容"
        )
        cleaned = strip_leaked_chat_evidence(answer)
        self.assertIn("仓库蓝湖链接", cleaned)
        self.assertNotIn("【消息原文】", cleaned)
        self.assertNotIn("messageId", cleaned)

    def test_enforce_strips_when_not_explicit(self):
        """用户没要原文 → 强制剥离模型复读的原文。"""
        answer = "结论：找到了。" + RAW_LINES
        out = _enforce_chat_evidence(answer, [], "小助手查一下11月绩效")
        self.assertNotIn("messageId", out)
        self.assertIn("找到了", out)

    def test_enforce_keeps_when_explicit(self):
        """用户明确要原文 → 不剥离。"""
        answer = "逐条如下：" + RAW_LINES
        out = _enforce_chat_evidence(answer, [], "把刚才的原话发我")
        self.assertIn("messageId", out)

    def test_plain_answer_untouched(self):
        answer = "今天天气不错，适合出门。"
        self.assertEqual(strip_leaked_chat_evidence(answer), answer)


if __name__ == "__main__":
    unittest.main()
