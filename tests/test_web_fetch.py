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

from app.runtime import reply_bot  # noqa: E402
from app.agent_core.web_fetch import (assert_public_url, content_shape,  # noqa: E402
                                  extract_text, extract_title)


class _AsyncTestCase(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)


def _fetch(text: str, *, thin: bool = False, title: str = "页面标题") -> dict:
    return {"ok": True, "url": "https://example.com/a", "final_url": "https://example.com/a",
            "title": title, "text": text, "chars": len(text), "status": 200,
            "error": "", "thin": thin, "prose_chars": 0, "prose_ratio": 0.0}


def _probe(**kw) -> dict:
    base = {"platform": "", "text": "", "title": "", "video": False,
            "transcript": False, "note": "", "error": ""}
    base.update(kw)
    return base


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

    def test_fetch_tool_marks_thin_page(self) -> None:
        """页面壳要如实标注，别让模型当成正文（2026-12-16 B 站事故）。"""
        with patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                          return_value=_fetch("导航\n登录\n263.7万", thin=True)):
            out = self.run_async(
                reply_bot._tool_fetch_url({"url": "https://example.com/a"}, {}))
        self.assertIn("页面框架文本", out)
        self.assertIn("agent_reach", out)

    def test_fast_path_prefers_original_text(self) -> None:
        fake = _fetch("正文" * 60)
        reply = AsyncMock()
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=_probe()), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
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
        fake = _fetch("正文" * 60, title="北京大学简介")
        reply = AsyncMock()
        question = ("https://www.pku.edu.cn/about.html 你根据这篇文章我会问你三个问题 "
                    "北京大学什么时候创办的？ 北京大学现在校长是谁？ "
                    "北京大学是什么时候成为了211工程大学?")
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=_probe()), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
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


class TestVideoLinkHonesty(_AsyncTestCase):
    """视频链接：页面 HTML 里没有视频正文，不许说成「已抓取原文」（2026-12-16 事故）。"""

    BILI = "https://www.bilibili.com/video/BV11EyFzKEWv"

    def test_video_without_transcript_says_what_is_missing(self) -> None:
        reply = AsyncMock()
        probe = _probe(platform="bilibili", video=True, text="一句话简介",
                       note="B 站字幕需要登录（管理员执行 `agent-reach login bilibili`）")
        furniture = "标题_哔哩哔哩_bilibili\n一句话简介\n263.7万\n5213\n11.2万"
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=probe), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value=_fetch(furniture, thin=True)), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid", self.BILI + " 这个视频讲了什么", None, reply))
        self.assertTrue(handled)
        sent = reply.await_args.args[0]
        self.assertNotIn("已直接抓取原文", sent)
        self.assertIn("字幕", sent)
        self.assertIn("登录", sent)
        self.assertIn("摘要正文", sent)
        note = str(summarize.await_args.kwargs.get("material_note") or "")
        self.assertIn("没有视频正文", note)

    def test_transcript_is_used_when_available(self) -> None:
        reply = AsyncMock()
        probe = _probe(platform="bilibili", video=True, transcript=True,
                       text="00:00:01 大家好，今天聊英伟达")
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=probe), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value=_fetch("页面壳", thin=True)), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid", self.BILI + " 这个视频讲了什么", None, reply))
        self.assertTrue(handled)
        self.assertIn("今天聊英伟达", summarize.await_args.args[2])
        self.assertIn("字幕", reply.await_args.args[0])
        self.assertNotIn("已直接抓取原文", reply.await_args.args[0])
        self.assertEqual(summarize.await_args.kwargs.get("material_note"), "")

    def test_platform_text_preferred_over_scraped_shell(self) -> None:
        reply = AsyncMock()
        probe = _probe(platform="github", text="README 正文" * 200)
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=probe), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value=_fetch("导航 登录 文件列表", thin=True)), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid", "https://github.com/x/y 总结这个仓库", None, reply))
        self.assertTrue(handled)
        self.assertIn("README 正文", summarize.await_args.args[2])
        sent = reply.await_args.args[0]
        self.assertIn("github", sent)
        self.assertNotIn("已直接抓取原文", sent)

    def test_thin_page_without_platform_is_flagged(self) -> None:
        """CLI 未安装 / 未命中平台时，页面壳也不能说成原文。"""
        reply = AsyncMock()
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          side_effect=RuntimeError("cli missing")), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value=_fetch("导航\n登录\n263.7万", thin=True)), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文") as summarize:
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid", self.BILI + " 这个视频讲了什么", None, reply))
        self.assertTrue(handled)
        sent = reply.await_args.args[0]
        self.assertNotIn("已直接抓取原文", sent)
        self.assertIn("页面", sent)
        self.assertIn("没有正文", str(summarize.await_args.kwargs.get("material_note")))

    def test_generic_article_keeps_original_wording(self) -> None:
        reply = AsyncMock()
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=_probe(error="RATE_LIMITED")), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value=_fetch("正文" * 60)), \
                patch.object(reply_bot, "_summarize_webpage",
                             new_callable=AsyncMock, return_value="摘要正文"):
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid",
                "https://example.gov.cn/a 总结这篇文章", None, reply))
        self.assertTrue(handled)
        self.assertIn("已直接抓取原文并摘要", reply.await_args.args[0])

    def test_fetch_failure_still_falls_back_to_nothing(self) -> None:
        """平台也没拿到正文时保持原行为：交回原管线，不发半截答复。"""
        reply = AsyncMock()
        with patch.object(reply_bot, "read_url_info", new_callable=AsyncMock,
                          return_value=_probe()), \
                patch.object(reply_bot, "fetch_url", new_callable=AsyncMock,
                             return_value={"ok": False, "error": "HTTP 403", "text": "",
                                           "chars": 0, "title": "", "thin": False}):
            handled = self.run_async(reply_bot.maybe_summarize_url(
                "cid", "用户", "oid",
                "https://example.gov.cn/a 总结这篇文章", None, reply))
        self.assertFalse(handled)
        reply.assert_not_awaited()


class TestContentShape(_AsyncTestCase):
    """「页面有没有成段正文」只由抓取层判定一次，快路径不再自己写规则。"""

    def test_article_is_not_thin(self) -> None:
        line = ("这是一段足够长的正文内容，用于验证成段正文的判定逻辑是否正确；"
                "真实文章的一个自然段通常会有几十个字。")
        shape = content_shape("\n".join([line] * 12))
        self.assertFalse(shape["thin"], shape)

    def test_furniture_page_is_thin(self) -> None:
        text = "\n".join(["首页", "登录", "263.7万", "11.2万", "推荐视频"] * 30)
        shape = content_shape(text)
        self.assertTrue(shape["thin"], shape)



if __name__ == "__main__":
    unittest.main()
