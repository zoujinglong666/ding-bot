# -*- coding: utf-8 -*-
"""回归：URL 识别、安全校验、正文提取与直接摘要快路径。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import reply_bot  # noqa: E402
from agent_core.web_fetch import assert_public_url, extract_text, extract_title  # noqa: E402


class _AsyncTestCase(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)


class TestWebFetch(_AsyncTestCase):
    def test_private_url_rejected(self) -> None:
        _, error = self.run_async(assert_public_url("http://127.0.0.1:8080/a"))
        self.assertIn("私网", error)
        _, error = self.run_async(assert_public_url("file:///etc/passwd"))
        self.assertIn("http/https", error)

    def test_extract_text_and_title(self) -> None:
        html = ("<html><head><title>示例政策</title><style>x{}</style></head>"
                "<body><nav>首页 登录</nav><article><h1>示例政策</h1>"
                "<p>这是一段足够长的正文内容，用于验证脚本标签被移除。</p>"
                "<p>第二条规定了办理时间和办理方式。</p></article>"
                "<footer>版权所有 ICP备123号</footer></body></html>")
        self.assertEqual(extract_title(html), "示例政策")
        text = extract_text(html)
        self.assertIn("这是一段足够长的正文内容", text)
        self.assertIn("第二条规定了办理时间", text)
        self.assertNotIn("登录", text)
        self.assertNotIn("ICP备", text)

    def test_pick_url_and_summary_intent(self) -> None:
        url = reply_bot._pick_url(
            "@智能小助手 https://example.gov.cn/a/b.html 总结这篇文章 越详细越好")
        self.assertEqual(url, "https://example.gov.cn/a/b.html")
        self.assertTrue(reply_bot._URL_SUMMARY_RE.search("总结这篇文章"))
        self.assertFalse(reply_bot._URL_SUMMARY_RE.search("今天谁发言最多"))

    def test_url_qa_intent_detection(self) -> None:
        pku = ("https://www.pku.edu.cn/about.html 你根据这篇文章我会问你三个问题 "
               "北京大学什么时候创办的？ 北京大学现在校长是谁？ "
               "北京大学是什么时候成为了211工程大学?")
        self.assertTrue(reply_bot._looks_like_url_qa(pku))
        self.assertTrue(reply_bot._looks_like_url_qa(
            "https://example.gov.cn/a 按原文回答以下问题：办理要多久？费用多少？"))
        self.assertFalse(reply_bot._looks_like_url_qa("今天群里谁发言最多？"))

    def test_fetch_tool_returns_structured_text(self) -> None:
        fake = {"ok": True, "title": "文章标题", "text": "正文内容" * 30,
                "chars": 120, "final_url": "https://example.gov.cn/a"}
        with patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                          return_value=fake):
            out = self.run_async(
                reply_bot._tool_fetch_url({"url": "https://example.gov.cn/a"}, {}))
        self.assertIn("标题：文章标题", out)
        self.assertIn("正文（120字）", out)

    def test_fast_path_prefers_original_text(self) -> None:
        fake = {"ok": True, "title": "政策原文", "text": "正文" * 60,
                "chars": 120, "final_url": "https://example.gov.cn/a"}
        reply = AsyncMock()
        with patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                          return_value=fake), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid",
                "https://example.gov.cn/a 总结这篇文章 越详细越好",
                None, reply))
        self.assertTrue(handled)
        reply.assert_awaited_once()
        self.assertIn("已直接抓取原文并摘要", reply.await_args.args[0])
        self.assertFalse(summarize.await_args.kwargs["is_qa"])

    def test_fast_path_answers_questions_from_original_text(self) -> None:
        fake = {"ok": True, "title": "北京大学简介", "text": "正文" * 60,
                "chars": 120, "final_url": "https://www.pku.edu.cn/about.html"}
        reply = AsyncMock()
        question = ("https://www.pku.edu.cn/about.html 你根据这篇文章我会问你三个问题 "
                    "北京大学什么时候创办的？ 北京大学现在校长是谁？ "
                    "北京大学是什么时候成为了211工程大学?")
        with patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                          return_value=fake), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="1. 1898年……") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid", question, None, reply))
        self.assertTrue(handled)
        self.assertTrue(summarize.await_args.kwargs["is_qa"])
        reply.assert_awaited_once()
        self.assertIn("逐题作答", reply.await_args.args[0])
        self.assertEqual(reply.await_args.args[1], "URL-QA")


if __name__ == "__main__":
    unittest.main()
