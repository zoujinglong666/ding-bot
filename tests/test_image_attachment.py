# -*- coding: utf-8 -*-
"""图片附件回归：媒体占位符归一、审批附件可读化、入站图片结构化描述。

对应线上反馈（2026-12-08）：
1. 用户发 `[图片](mediaId=...)` 时，mediaId 会被原样交给模型，模型把它当正文复述；
   纯图片消息也因此被判成「有文字问题」，绕过视觉理解。
2. 审批详情里 DDPhotoField / DDAttachment 的值是一串 mediaId，回读时直接打印，
   用户看不懂、模型会复述内部 ID。
3. 入站图片只做泛描述，请假单/审批单截图里的字段（类型/时间/事由）读不出来。
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import chat_tools  # noqa: E402
from app.tools import office_tools  # noqa: E402
from app.runtime import reply_bot  # noqa: E402


class TestMediaTokenNormalization(unittest.TestCase):
    """媒体占位符必须全部归一成 [媒体]，且不能误伤普通 markdown 链接。"""

    def test_plain_image_placeholder_is_normalized(self) -> None:
        # 旧正则只认「[图片消息](...)」，这种形态会漏网。
        for raw in ("[图片](mediaId=abc123)", "[文件](mediaId=abc123)",
                    "[图片消息](mediaId=abc123)", "[图片]", "[附件]"):
            self.assertIn("[媒体]", chat_tools.clean_text(raw), raw)

    def test_media_id_never_leaks_into_question(self) -> None:
        q = chat_tools.extract_question(
            f"{chat_tools.MENTION} [图片](mediaId=SECRET-abc123)")
        self.assertEqual(q, "")
        cleaned = chat_tools.clean_text("[图片](mediaId=SECRET-abc123) 这是啥")
        self.assertNotIn("SECRET", cleaned)
        self.assertIn("[媒体]", cleaned)

    def test_normalization_is_idempotent(self) -> None:
        once = chat_tools.clean_text("[图片](mediaId=abc)")
        twice = chat_tools.clean_text(once)
        self.assertEqual(once, twice)
        # [媒体] 仍要能被识别为媒体，否则纯图片消息会被当成文本
        self.assertTrue(chat_tools.MEDIA_TOKEN_RE.search(once))

    def test_plain_links_are_not_touched(self) -> None:
        text = "看下 [需求文档](https://example.com/doc) 里的排期"
        out = chat_tools.clean_text(text)
        self.assertIn("https://example.com/doc", out)
        self.assertNotIn("[媒体]", out)


class TestApprovalAttachmentDisplay(unittest.TestCase):
    """审批详情里的附件字段只给数量，不给 mediaId。"""

    def test_json_array_of_media_ids(self) -> None:
        val = json.dumps(["mid-0000000000000001", "mid-0000000000000002"])
        shown, is_media = office_tools._approval_field_display("图片", val)
        self.assertTrue(is_media)
        self.assertIn("2 张", shown)
        self.assertNotIn("mid-", shown)

    def test_single_long_id_under_attachment_label(self) -> None:
        shown, is_media = office_tools._approval_field_display(
            "病假证明附件", "abcdefghijklmnop123456")
        self.assertTrue(is_media)
        self.assertIn("1 张", shown)
        self.assertNotIn("abcdefghijklmnop", shown)

    def test_plain_text_field_is_unchanged(self) -> None:
        shown, is_media = office_tools._approval_field_display("请假事由", "有事请假")
        self.assertFalse(is_media)
        self.assertEqual(shown, "有事请假")

    def test_url_value_is_not_mistaken_for_media(self) -> None:
        shown, is_media = office_tools._approval_field_display(
            "图片说明", "https://example.com/very/long/path/abcdefghijkl")
        self.assertFalse(is_media)
        self.assertIn("example.com", shown)


class TestApprovalDetailRender(unittest.TestCase):
    """端到端：附件字段渲染成可读说明，内部 ID 不出现在回复里。"""

    def test_detail_marks_attachment_without_leaking_id(self) -> None:
        payload = {"result": {
            "status": "COMPLETED",
            "processInstanceTitle": "HR-001休假申请流程",
            "originatorDeptName": "前端组",
            "formValueVOS": [
                {"name": "请假类型", "value": "调休"},
                {"name": "请假事由", "value": "有事请假"},
                {"name": "图片", "value": json.dumps(["mid-0000000000000001"])},
            ],
            "tasks": [],
        }}
        with patch.object(office_tools, "run_dws_json",
                          AsyncMock(return_value=payload)):
            out = asyncio.run(office_tools._tool_approval_detail(
                {"instance_id": "iid-1"}, {}))

        self.assertIn("请假类型：调休", out)
        self.assertIn("图片附件 1 张", out)
        self.assertNotIn("mid-0000000000000001", out)
        self.assertIn("打开审批单查看", out)


class TestInboundImagePrompt(unittest.TestCase):
    """入站图片提示词必须要求逐字段读出，而不是一句泛描述。"""

    def test_prompt_asks_for_field_lines(self) -> None:
        prompt = reply_bot._INBOUND_IMAGE_PROMPT
        self.assertIn("字段：值", prompt)
        self.assertIn("附件", prompt)
        self.assertIn("400", prompt)

    def test_vision_request_uses_field_prompt(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 200
        captured: dict = {}

        async def fake_run_dws(args, timeout=0):
            out = args[args.index("--output") + 1]
            with open(out, "wb") as f:
                f.write(png)
            return "ok"

        async def fake_resolve(cid: str) -> str:
            return "cidFULL"

        async def fake_vision(role, messages=None, timeout=0):
            captured["messages"] = messages or []
            return "请假类型：调休\n开始时间：2026-12-09 09:00"

        evt = {"content": "[图片](mediaId=mid-1)", "message_id": "m1",
               "conversation_id": "cidX"}
        with patch.object(reply_bot, "resolve_full_cid", fake_resolve), \
                patch.object(reply_bot, "run_dws", fake_run_dws), \
                patch.object(reply_bot.vision_tools, "describe_image",
                             AsyncMock(return_value=None)), \
                patch.object(reply_bot, "_langchain_text", fake_vision), \
                patch("app.tools.media_registry.register"):
            text = asyncio.run(reply_bot.describe_inbound_image(evt))

        blocks = captured["messages"][0]["content"]
        self.assertEqual(blocks[0]["type"], "text")
        self.assertIn("字段：值", blocks[0]["text"])
        self.assertEqual(blocks[1]["type"], "image_url")
        # describe_inbound_image 只返回描述本身，拼进问题由主链路完成；
        # 这里验证结构化结果原样带出，不被截断或改写。
        self.assertIn("请假类型", text or "")


class TestLeaveQuestionStillClean(unittest.TestCase):
    """图片描述不能污染请假槽位（历史修复不能回退）。"""

    def test_image_note_is_stripped_before_slot_parsing(self) -> None:
        ctx = {"question": "帮我请假\n（用户随消息发了一张图片，图片内容："
                           "开始时间 2026-12-09，请假类型 调休）"}
        cleaned = office_tools._clean_leave_question(ctx)
        self.assertEqual(cleaned, "帮我请假")
        self.assertNotIn("2026-12-09", cleaned)


if __name__ == "__main__":
    unittest.main()
