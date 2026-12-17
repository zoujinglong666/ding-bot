# -*- coding: utf-8 -*-
"""回归：模型 JSON 输出带前后多余文字/fence 时仍能解析。

复现的真实故障：speak_gate/relevance 此前只在 startswith("```") 时剥 fence，
模型先说一句「好的，判断如下：」再给 JSON 就整体解析失败 → 实测占主动决策失败多数。
"""
import unittest

from app.agent_core import relevance
from app.agent_core import speak_gate as sg
from app.agent_core.json_extract import extract_json_obj

PAYLOAD = '{"probability": 0.82, "uncertainty": 0.1, "reason": "在问我"}'


class JsonExtractTest(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(extract_json_obj(PAYLOAD)["probability"], 0.82)

    def test_code_fence(self):
        self.assertEqual(extract_json_obj(f"```json\n{PAYLOAD}\n```")["probability"], 0.82)

    def test_leading_text_before_fence(self):
        """模型先说话再给 fence —— 这是此前解析失败的主因。"""
        text = f"好的，判断如下：\n```json\n{PAYLOAD}\n```"
        self.assertEqual(extract_json_obj(text)["probability"], 0.82)

    def test_leading_text_before_bare_json(self):
        text = f"我的判断是：{PAYLOAD}"
        self.assertEqual(extract_json_obj(text)["probability"], 0.82)

    def test_trailing_text(self):
        text = f"{PAYLOAD}\n\n以上是我的判断。"
        self.assertEqual(extract_json_obj(text)["probability"], 0.82)

    def test_trailing_comma_tolerated(self):
        self.assertEqual(extract_json_obj('{"a": 1,}')["a"], 1)

    def test_garbage_returns_none(self):
        for bad in ("", "完全不是 JSON", "12345", "[1,2,3]", None):
            self.assertIsNone(extract_json_obj(bad), repr(bad))


class SpeakGateParseRobustnessTest(unittest.TestCase):
    def test_leading_text_now_parses(self):
        q, u, reason, _ = sg._parse_verdict(f"好的，判断如下：\n```json\n{PAYLOAD}\n```")
        self.assertAlmostEqual(q, 0.82)
        self.assertAlmostEqual(u, 0.1)
        self.assertEqual(reason, "在问我")

    def test_legacy_speak_bool_still_supported(self):
        q, _, _, _ = sg._parse_verdict('{"speak": true}')
        self.assertAlmostEqual(q, 0.9)
        q, _, _, _ = sg._parse_verdict('{"speak": false}')
        self.assertAlmostEqual(q, 0.1)

    def test_unparsable_still_conservative(self):
        q, u, reason, _ = sg._parse_verdict("完全不是 JSON")
        self.assertEqual(q, 0.0)
        self.assertEqual(u, 1.0)
        self.assertIn("无法解析", reason)


class RelevanceParseRobustnessTest(unittest.TestCase):
    def test_leading_text_now_parses(self):
        text = ('好的，判断如下：\n```json\n'
                '{"relevance":"direct","signal":"insult","salience":0.9,"reason":"骂我"}\n```')
        r = relevance.parse(text)
        self.assertEqual(r.relevance, relevance.DIRECT)
        self.assertEqual(r.signal, relevance.SIG_INSULT)
        self.assertAlmostEqual(r.salience, 0.9)

    def test_unparsable_still_fail_closed(self):
        r = relevance.parse("完全不是 JSON")
        self.assertEqual(r.relevance, relevance.NONE)
        self.assertFalse(r.relevant)


if __name__ == "__main__":
    unittest.main()
