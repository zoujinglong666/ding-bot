# -*- coding: utf-8 -*-
"""图片生成缓存：相同提示词在 TTL 内复用结果，避免重复调用付费模型。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import media_tools as mt


class _FakeResp:
    def __init__(self, payload=None, status=200, body=b"png"):
        self._payload = payload or {}
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self._payload

    async def read(self):
        return self._body


def test_same_prompt_hits_cache(monkeypatch):
    posts = []

    class _FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            posts.append(json)
            return _FakeResp({"data": [{"url": "https://agnes.example/img.png"}]})

        def get(self, url, timeout=None):
            return _FakeResp()

    async def fake_rehost(session, data):
        return "https://hosted.example/img.png"

    monkeypatch.setattr(mt.aiohttp, "ClientSession", _FakeSession)
    monkeypatch.setattr(mt, "rehost_bytes", fake_rehost)
    monkeypatch.setenv("AGNES_API_KEY", "test-key")
    mt._IMAGE_CACHE.clear()

    first = asyncio.run(mt.generate_image("a red bicycle"))
    second = asyncio.run(mt.generate_image("a red bicycle"))

    assert first == second == "https://hosted.example/img.png"
    assert len(posts) == 1  # 第二次命中内存缓存，不再请求模型
    mt._IMAGE_CACHE.clear()


def test_different_prompt_does_not_share_cache(monkeypatch):
    posts = []

    class _FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            posts.append(json)
            return _FakeResp({"data": [{"url": "https://agnes.example/img.png"}]})

        def get(self, url, timeout=None):
            return _FakeResp()

    async def fake_rehost(session, data):
        return "https://hosted.example/img.png"

    monkeypatch.setattr(mt.aiohttp, "ClientSession", _FakeSession)
    monkeypatch.setattr(mt, "rehost_bytes", fake_rehost)
    monkeypatch.setenv("AGNES_API_KEY", "test-key")
    mt._IMAGE_CACHE.clear()

    asyncio.run(mt.generate_image("a red bicycle"))
    asyncio.run(mt.generate_image("a blue bicycle"))

    assert len(posts) == 2
    assert posts[0]["prompt"] == "a red bicycle"
    assert posts[1]["prompt"] == "a blue bicycle"
    mt._IMAGE_CACHE.clear()
