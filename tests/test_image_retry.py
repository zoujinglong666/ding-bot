# -*- coding: utf-8 -*-
"""2026-12-08 修复：图片生成一次重试与失败原因分类回归。"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import media_tools  # noqa: E402
from app.integrations import model_gateway  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402


class TestImageProviderSenseNova(unittest.TestCase):
    """2026-12-16：生图统一走 SenseNova，视频仍走 Agnes。"""

    def test_image_model_defaults_to_sensenova(self) -> None:
        # reply_bot 导入时会 load_dotenv(override=True)，必须显式置空避免本机 .env 干扰。
        with patch.dict("os.environ", {"MEDIA_IMAGE_MODEL": "", "SENSENOVA_IMAGE_MODEL": ""}):
            self.assertEqual(model_gateway.image_model(), "sensenova-u1.5-lite")

    def test_image_endpoint_and_key_use_sensenova(self) -> None:
        with patch.dict("os.environ", {
            "SENSENOVA_BASE_URL": "https://token.sensenova.cn/v1",
            "SENSENOVA_API_KEY": "sk-sensenova-test",
            "SENSENOVA_IMAGE_MODEL": "sensenova-u1.5-lite",
            "AGNES_API_KEY": "agnes-should-not-leak",
        }):
            url, body, headers = media_tools._build_image_request("康熙画像")
        self.assertEqual(url, "https://token.sensenova.cn/v1/images/generations")
        self.assertEqual(headers["Authorization"], "Bearer sk-sensenova-test")
        self.assertNotIn("agnes", headers["Authorization"].lower())
        self.assertEqual(body["model"], "sensenova-u1.5-lite")
        self.assertEqual(body["prompt"], "康熙画像")
        self.assertEqual(body["n"], 1)
        self.assertEqual(body["response_format"], "url")
        self.assertNotIn("extra_body", body)

    def test_video_config_still_agnes(self) -> None:
        with patch.dict("os.environ", {"MEDIA_BASE_URL": "", "MEDIA_VIDEO_MODEL": ""}):
            self.assertEqual(model_gateway.media_base(), "https://apihub.agnes-ai.com/v1")
            self.assertEqual(model_gateway.video_model(), "agnes-video-2.5-flash")


class TestImageRetry(unittest.TestCase):
    def test_network_failure_retries_once(self) -> None:
        with patch.object(
            media_tools, "_generate_image_once",
            AsyncMock(side_effect=[(None, media_tools.IMAGE_FAIL_NETWORK),
                                   ("https://img.example/a.png", "")]),
        ) as once:
            url, reason = asyncio.run(media_tools.generate_image_ex("portrait", 60, retries=1))
        self.assertEqual(url, "https://img.example/a.png")
        self.assertEqual(reason, "")
        self.assertEqual(once.await_count, 2)

    def test_content_block_does_not_retry(self) -> None:
        with patch.object(
            media_tools, "_generate_image_once",
            AsyncMock(return_value=(None, media_tools.IMAGE_FAIL_CONTENT)),
        ) as once:
            url, reason = asyncio.run(media_tools.generate_image_ex("nsfw", 60, retries=1))
        self.assertIsNone(url)
        self.assertEqual(reason, media_tools.IMAGE_FAIL_CONTENT)
        once.assert_awaited_once()

    def test_failure_classifier_detects_policy_text(self) -> None:
        self.assertEqual(
            media_tools._classify_image_failure(media_tools.IMAGE_FAIL_EMPTY,
                                                "blocked by content policy"),
            media_tools.IMAGE_FAIL_CONTENT)
        self.assertEqual(
            media_tools._classify_image_failure(media_tools.IMAGE_FAIL_UNKNOWN,
                                                "connection reset"),
            media_tools.IMAGE_FAIL_UNKNOWN)


class TestImageFailureMessage(unittest.TestCase):
    def test_network_message_mentions_retry_not_prompt(self) -> None:
        out = rb._image_failure_reply([media_tools.IMAGE_FAIL_NETWORK])
        self.assertIn("连接超时", out)
        self.assertIn("自动重试", out)
        self.assertNotIn("换个描述", out)

    def test_content_message_mentions_safety(self) -> None:
        out = rb._image_failure_reply([media_tools.IMAGE_FAIL_CONTENT])
        self.assertIn("内容安全限制", out)

    def test_empty_message_mentions_no_result(self) -> None:
        out = rb._image_failure_reply([media_tools.IMAGE_FAIL_EMPTY])
        self.assertIn("没有返回可用结果", out)

    def test_image_intent_sends_classified_message(self) -> None:
        intent = {"intent": "image_gen",
                  "slots": {"count": "1", "prompts": ["康熙画像"]}}
        with patch.object(rb, "generate_image_ex",
                          AsyncMock(return_value=(None, media_tools.IMAGE_FAIL_NETWORK))), \
             patch.object(rb, "send_reply", AsyncMock(return_value=True)) as send:
            # deadline 必须用 monotonic 基准（_remaining 以 time.monotonic 计算）；
            # 写死的小数字在机器 uptime 较大时会被判成「没时间」而直接跳过生成。
            done = asyncio.run(rb.maybe_answer_image_intent(
                "cid-image", "张三", "给我画一个康熙的画像", intent,
                time.monotonic() + 120))
        self.assertTrue(done)
        texts = [str(c.args[1]) for c in send.await_args_list]
        self.assertTrue(any("连接超时" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
