# -*- coding: utf-8 -*-
"""SenseNova 图片视觉理解：禅道 bug 详情图片 + 入站图片共用唯一入口。

覆盖：
- vision_tools 走 SenseNova OpenAI 兼容端点（sensenova-6.9-flash）；
- 禅道 bug 页面里的截图/图片附件会被抓取并交给视觉模型理解，描述进入摘要与
  CodeBuddy prompt；
- 视觉模型不可用/失败时如实标注未识别，不编造；
- 跨站图片地址不下载（防 SSRF / 泄露禅道登录 Cookie）；
- 入站图片优先走同一视觉入口。
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import codebuddy_tools  # noqa: E402
from app.runtime import reply_bot  # noqa: E402
from app.tools import vision_tools  # noqa: E402
from app.flows import zentao_flow  # noqa: E402
from app.tools import zentao_tools  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200
BUG_URL = "https://zentao.dev.ctonetech.net/bug-view-7734.html"
BUG_HTML = """<html><head><title>7734 登录页偶发 500 - 禅道</title></head><body>
<div id="main">
<table>
<tr><th>严重程度</th><td>严重</td></tr>
<tr><th>状态</th><td>激活</td></tr>
</table>
<div>打开登录页偶发 500 <img src="/file-read-101.png" alt="报错截图"></div>
<div><img src="/theme/default/images/icon.png" alt="icon"></div>
<a href="/file-download-102.jpg">复现截图.jpg</a>
<img src="http://evil.example/steal.png" alt="外部图">
</div></body></html>"""


class _FakeResp:
    def __init__(self, *, text: str = "", body: bytes = b"", status: int = 200,
                 url: str = "", headers: dict | None = None):
        self._text = text
        self._body = body
        self.status = status
        self.url = url
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self._text

    async def read(self):
        return self._body


class _FakeSession:
    def __init__(self, pages: dict[str, str], images: dict[str, bytes]):
        self.pages = pages
        self.images = images
        self.calls: list[tuple[str, str]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append(("GET", url))
        path = urlparse(url).path
        if path in self.images:
            return _FakeResp(body=self.images[path], url=url,
                             headers={"Content-Type": "image/png"})
        if path in self.pages:
            return _FakeResp(text=self.pages[path], url=url)
        return _FakeResp(status=404, url=url)

    def post(self, url, data=None, allow_redirects=True, timeout=None, **kwargs):
        self.calls.append(("POST", url))
        return _FakeResp(
            text="<script>self.location='/bug-view-7734.html';</script>",
            url=url)


class TestVisionTools(unittest.TestCase):
    def test_unconfigured_returns_none_without_client(self) -> None:
        with patch.dict("os.environ", {"SENSENOVA_API_KEY": ""}):
            with patch.object(vision_tools, "AsyncOpenAI",
                              side_effect=AssertionError("未配置不应创建客户端")):
                self.assertIsNone(asyncio.run(vision_tools.describe_image(
                    PNG, "image/png", "描述这张图")))

    def test_sends_sensenova_request_shape(self) -> None:
        captured: dict = {}

        class FakeCompletions:
            async def create(self, **kwargs):
                captured.update(kwargs)
                msg = type("M", (), {"content": "错误弹窗：500"})()
                choice = type("C", (), {"message": msg})()
                return type("R", (), {"choices": [choice]})()

        class FakeClient:
            def __init__(self, **kwargs):
                captured["client"] = kwargs
                self.chat = type("Chat", (), {
                    "completions": FakeCompletions()})()

            async def close(self):
                captured["closed"] = True

        with patch.dict("os.environ", {
                "SENSENOVA_API_KEY": "sk-test",
                "SENSENOVA_BASE_URL": "",
                "SENSENOVA_VISION_MODEL": ""}):
            with patch.object(vision_tools, "AsyncOpenAI", FakeClient):
                text = asyncio.run(vision_tools.describe_image(
                    PNG, "image/png", "读图"))

        self.assertEqual(text, "错误弹窗：500")
        self.assertEqual(captured["client"]["base_url"],
                         "https://token.sensenova.cn/v1")
        self.assertEqual(captured["client"]["api_key"], "sk-test")
        self.assertEqual(captured["model"], "sensenova-6.9-flash")
        # sensenova-6.9-flash 先输出 reasoning，max_tokens 太小会被思考耗尽导致 content 为空
        self.assertEqual(captured["max_tokens"], 2048)
        msgs = captured["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("图像识别专家", msgs[0]["content"])
        content = msgs[1]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith(
            "data:image/png;base64,"))
        self.assertTrue(captured.get("closed"))

    def test_reasoning_exhausted_retries_with_larger_budget(self) -> None:
        calls: list[int] = []

        class FakeCompletions:
            async def create(self, **kwargs):
                calls.append(kwargs["max_tokens"])
                if kwargs["max_tokens"] < 4096:
                    msg = type("M", (), {"content": None})()
                    choice = type("C", (), {"message": msg,
                                            "finish_reason": "length"})()
                else:
                    msg = type("M", (), {"content": "重试后读出的界面内容"})()
                    choice = type("C", (), {"message": msg,
                                            "finish_reason": "stop"})()
                return type("R", (), {"choices": [choice]})()

        class FakeClient:
            def __init__(self, **kwargs):
                self.chat = type("Chat", (), {
                    "completions": FakeCompletions()})()

            async def close(self):
                pass

        with patch.dict("os.environ", {"SENSENOVA_API_KEY": "sk-test"}):
            with patch.object(vision_tools, "AsyncOpenAI", FakeClient):
                text = asyncio.run(vision_tools.describe_image(
                    PNG, "image/png", "读图"))
        self.assertEqual(text, "重试后读出的界面内容")
        self.assertEqual(calls, [2048, 4096])

    def test_sniff_image_mime(self) -> None:
        self.assertEqual(vision_tools.sniff_image_mime(PNG), "image/png")
        self.assertEqual(vision_tools.sniff_image_mime(b"\xff\xd8\xff" + b"0" * 20),
                         "image/jpeg")
        self.assertEqual(vision_tools.sniff_image_mime(b"not an image"), "")


class TestZentaoBugImages(unittest.TestCase):
    def test_parse_extracts_bug_images_only(self) -> None:
        parsed = zentao_tools.parse_bug_page(BUG_HTML, BUG_URL)
        images = parsed.get("images") or []
        self.assertEqual(len(images), 2)
        names = [x.get("name") for x in images]
        self.assertIn("报错截图", names)
        self.assertIn("复现截图.jpg", names)
        for item in images:
            self.assertTrue(str(item.get("url") or "").startswith(
                "https://zentao.dev.ctonetech.net/"), item)
        self.assertNotIn("主题图标", "".join(names))

    def test_fetch_bug_describes_images_for_summary_and_prompt(self) -> None:
        session = _FakeSession(
            pages={"/bug-view-7734.html": BUG_HTML},
            images={"/file-read-101.png": PNG,
                    "/file-download-102.jpg": PNG})
        env = {"ZENTAO_BASE_URL": "https://zentao.dev.ctonetech.net",
               "ZENTAO_ACCOUNT": "acct", "ZENTAO_PASSWORD": "pwd"}
        with patch.dict("os.environ", env), \
                patch.object(zentao_tools.aiohttp, "ClientSession",
                             return_value=session), \
                patch.object(vision_tools, "describe_image",
                             AsyncMock(return_value="图中登录页弹出 500 错误")) as vis:
            bug = asyncio.run(zentao_tools.fetch_bug(BUG_URL))

        notes = bug.get("image_notes") or []
        self.assertEqual(len(notes), 2)
        self.assertTrue(all(n.get("description") == "图中登录页弹出 500 错误"
                            for n in notes))
        summary = zentao_tools.summarize(bug)
        self.assertIn("图中登录页弹出 500 错误", summary)
        prompt = codebuddy_tools.build_prompt(bug, "D:\\repo")
        self.assertIn("图中登录页弹出 500 错误", prompt)
        self.assertEqual(vis.await_count, 2)
        called_urls = [u for _m, u in session.calls]
        self.assertFalse(any("evil.example" in u for u in called_urls),
                         "跨站图片地址不应被请求")
        self.assertTrue(any("/file-read-101.png" in u for u in called_urls))
        self.assertTrue(any("/file-download-102.jpg" in u for u in called_urls))

    def test_vision_failure_is_reported_not_fabricated(self) -> None:
        session = _FakeSession(
            pages={"/bug-view-7734.html": BUG_HTML},
            images={"/file-read-101.png": PNG,
                    "/file-download-102.jpg": PNG})
        env = {"ZENTAO_BASE_URL": "https://zentao.dev.ctonetech.net",
               "ZENTAO_ACCOUNT": "acct", "ZENTAO_PASSWORD": "pwd"}
        with patch.dict("os.environ", env), \
                patch.object(zentao_tools.aiohttp, "ClientSession",
                             return_value=session), \
                patch.object(vision_tools, "describe_image",
                             AsyncMock(return_value=None)), \
                patch.object(vision_tools, "configured", return_value=False):
            bug = asyncio.run(zentao_tools.fetch_bug(BUG_URL))

        notes = bug.get("image_notes") or []
        self.assertEqual(len(notes), 2)
        self.assertTrue(all(not n.get("description") for n in notes))
        self.assertTrue(all(n.get("error") for n in notes))
        summary = zentao_tools.summarize(bug)
        self.assertIn("未识别", summary)

    def test_bug_image_prompt_asks_for_short_defect_summary(self) -> None:
        prompt = zentao_tools._BUG_IMAGE_PROMPT
        self.assertIn("80 字以内", prompt)
        self.assertNotIn("400 字以内", prompt)

    def test_summarize_is_concise_and_drops_page_chrome(self) -> None:
        bug = {
            "id": "7823", "url": BUG_URL,
            "title": "7823采购入库新增编辑，明细金额没有实时计算变动",
            "fields": {"优先级": "3", "所属项目": "创通ERP项目 ERP二期",
                       "备注": "历史记录 添加备注 添加备注 保存 关闭"},
            "attachments": [],
            "raw_text": "返回\n7823\n提Bug\n重现步骤\n历史记录\n添加备注\n保存\n关闭\n",
            "comments": ["财务信息里的也是实时变动"],
            "image_notes": [{"name": "截图1", "description": "超长视觉描述" * 200}],
        }
        out = zentao_tools.summarize(bug)
        self.assertIn("采购入库新增编辑", out)
        self.assertNotIn("7823采购入库", out)
        self.assertIn("优先级：3", out)
        self.assertIn("财务信息里的也是实时变动", out)
        self.assertNotIn("历史记录", out)
        self.assertNotIn("添加备注", out)
        self.assertNotIn("页面正文", out)
        self.assertNotIn("超长视觉描述" * 30, out)
        self.assertLessEqual(len(out), 600)

    def test_start_shows_image_description_and_keeps_pending_serializable(self) -> None:
        bug = {"id": "7734", "url": BUG_URL, "title": "登录页偶发 500",
               "fields": {"状态": "激活"}, "attachments": [],
               "raw_text": "打开登录页偶发 500",
               "image_notes": [{"name": "报错截图", "href": "/file-read-101.png",
                                "description": "图中登录页弹出 500 错误"}]}
        try:
            with patch.dict("os.environ", {"ZENTAO_FIX_REPO": ""}):
                with patch.object(zentao_tools, "fetch_bug",
                                  AsyncMock(return_value=bug)):
                    out = asyncio.run(zentao_flow.start("cid", "oid", BUG_URL))
            self.assertIn("图中登录页弹出 500 错误", out)
            self.assertIsNotNone(zentao_flow._PENDING.get("oid"))
        finally:
            zentao_flow.clear()

    def test_cross_host_image_url_is_not_downloaded(self) -> None:
        session = _FakeSession(pages={}, images={})
        with patch.object(vision_tools, "describe_image", AsyncMock()) as vis:
            notes = asyncio.run(zentao_tools._describe_bug_images(
                session, "https://zentao.dev.ctonetech.net/", BUG_URL,
                [{"name": "外部图", "href": "http://evil.example/x.png",
                  "url": "http://evil.example/x.png"}]))
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].get("error"))
        self.assertFalse(session.calls)
        vis.assert_not_called()


class TestInboundImageUsesvisionTools(unittest.TestCase):
    def test_inbound_image_prefers_sensenova_vision(self) -> None:
        captured: dict = {}

        async def fake_run_dws(args, timeout=0):
            out = args[args.index("--output") + 1]
            with open(out, "wb") as f:
                f.write(PNG)
            return "ok"

        async def fake_resolve(cid: str) -> str:
            return "cidFULL"

        async def fake_describe(data, mime, prompt, *, timeout=30.0):
            captured["data"] = data
            captured["mime"] = mime
            captured["prompt"] = prompt
            return "请假类型：调休\n开始时间：2026-12-09 09:00"

        evt = {"content": "[图片](mediaId=mid-1)", "message_id": "m1",
               "conversation_id": "cidX"}
        with patch.object(reply_bot, "resolve_full_cid", fake_resolve), \
                patch.object(reply_bot, "run_dws", fake_run_dws), \
                patch.object(reply_bot.vision_tools, "describe_image", fake_describe), \
                patch.object(reply_bot, "_langchain_text",
                             AsyncMock(side_effect=AssertionError("不应走旧链路"))) \
                as legacy, \
                patch("app.tools.media_registry.register"):
            text = asyncio.run(reply_bot.describe_inbound_image(evt))

        self.assertIn("请假类型", text or "")
        self.assertEqual(captured["data"], PNG)
        self.assertEqual(captured["mime"], "image/png")
        self.assertIn("字段：值", captured["prompt"])
        legacy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
