# -*- coding: utf-8 -*-
"""Embedding 提供方抽象（本地 ONNX / OpenAI 兼容 API / 关闭）。

为什么默认走本地模型：
    实测现有两个网关都无法提供 embedding——Agnes 的模型列表里没有任何
    embedding 模型且请求返回 401；OpenRouter 返回 403（provider ToS）。
    因此默认使用 fastembed + BAAI/bge-small-zh-v1.5（ONNX，无需 torch）。

设计要点：
- 惰性加载：进程启动不加载模型，首次调用才加载（首次约 16s，含权重下载）。
- 失败即降级：加载或推理异常后标记为不可用，后续调用直接返回 None，
  路由层自动回退到字符 n-gram——绝不因为 embedding 不可用而让机器人不可用。
- LRU 缓存：示例向量与高频问题只计算一次。
- 后台预热：warmup_async() 让模型加载不阻塞首条用户消息。

环境变量：
    EMBEDDING_BACKEND        auto（默认）| local | api | none
    EMBEDDING_LOCAL_MODEL    默认 BAAI/bge-small-zh-v1.5
    EMBEDDING_API_BASE       OpenAI 兼容根地址（如 https://x/v1）
    EMBEDDING_API_KEY        API Key
    EMBEDDING_API_MODEL      embedding 模型名
    EMBEDDING_API_TIMEOUT    秒，默认 8
    EMBEDDING_CACHE_SIZE     LRU 条数，默认 512
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

BACKEND = (os.getenv("EMBEDDING_BACKEND", "auto") or "auto").strip().lower()
LOCAL_MODEL = (os.getenv("EMBEDDING_LOCAL_MODEL", "BAAI/bge-small-zh-v1.5")
               or "BAAI/bge-small-zh-v1.5").strip()
API_BASE = (os.getenv("EMBEDDING_API_BASE", "") or "").strip().rstrip("/")
API_KEY = (os.getenv("EMBEDDING_API_KEY", "") or "").strip()
API_MODEL = (os.getenv("EMBEDDING_API_MODEL", "") or "").strip()
try:
    API_TIMEOUT = float(os.getenv("EMBEDDING_API_TIMEOUT", "8") or 8)
except (TypeError, ValueError):
    API_TIMEOUT = 8.0
try:
    CACHE_SIZE = int(os.getenv("EMBEDDING_CACHE_SIZE", "512") or 512)
except (TypeError, ValueError):
    CACHE_SIZE = 512

BACKEND_NONE = "none"
BACKEND_LOCAL = "local"
BACKEND_API = "api"

# 标记不可用后多久允许重试：避免一次网络抖动或单次超长输入就让 embedding
# 永久失效到进程重启（此前 _FAILED=True 后没有任何恢复路径）。
RETRY_INTERVAL = float(os.getenv("EMBEDDING_RETRY_SECONDS", "300") or 300)

_LOCK = threading.RLock()
_MODEL = None
_ACTIVE: str | None = None
_FAILED = False
_FAILED_AT = 0.0
_CACHE: OrderedDict[str, tuple[float, ...]] = OrderedDict()


def _mark_failed(reason: str) -> str:
    global _ACTIVE, _FAILED, _FAILED_AT, _MODEL
    _FAILED = True
    _FAILED_AT = time.time()
    _ACTIVE = BACKEND_NONE
    _MODEL = None
    print(f"[EMBED] 已标记不可用（{RETRY_INTERVAL:.0f}s 后重试）：{reason}")
    return _ACTIVE


def _embed_api(texts: list[str]) -> list[list[float]]:
    payload = json.dumps({"model": API_MODEL, "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        f"{API_BASE}/embeddings", data=payload, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {API_KEY}"})
    with urllib.request.urlopen(req, timeout=API_TIMEOUT) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    data = body.get("data") or []
    if len(data) != len(texts):
        raise RuntimeError(f"返回向量数量不匹配：{len(data)} != {len(texts)}")
    return [[float(x) for x in (d.get("embedding") or [])] for d in data]


def _init() -> str:
    """惰性初始化，返回实际生效的 backend 名称。"""
    global _MODEL, _ACTIVE, _FAILED
    with _LOCK:
        if _ACTIVE is not None and _ACTIVE != BACKEND_NONE:
            return _ACTIVE
        if _FAILED:
            if time.time() - _FAILED_AT < RETRY_INTERVAL:
                return BACKEND_NONE
            print("[EMBED] 重试间隔已到，尝试重新初始化")
            _FAILED = False
            _ACTIVE = None
        if _ACTIVE == BACKEND_NONE and BACKEND == BACKEND_NONE:
            return BACKEND_NONE
        wanted = BACKEND if BACKEND in (
            "auto", BACKEND_LOCAL, BACKEND_API, BACKEND_NONE) else "auto"
        if wanted == BACKEND_NONE:
            _ACTIVE = BACKEND_NONE
            return _ACTIVE

        api_configured = bool(API_KEY and API_BASE and API_MODEL)
        if wanted in ("auto", BACKEND_API) and api_configured:
            try:
                _embed_api(["预热"])
                _ACTIVE = BACKEND_API
                print(f"[EMBED] 使用 API embedding：{API_MODEL}")
                return _ACTIVE
            except (urllib.error.URLError, OSError, ValueError, KeyError,
                    RuntimeError) as exc:
                print(f"[EMBED] API embedding 不可用：{exc}")
                if wanted == BACKEND_API:
                    return _mark_failed("API 后端不可用且未允许降级")

        if wanted in ("auto", BACKEND_LOCAL):
            try:
                from fastembed import TextEmbedding
                _MODEL = TextEmbedding(model_name=LOCAL_MODEL)
                _ACTIVE = BACKEND_LOCAL
                print(f"[EMBED] 使用本地 embedding：{LOCAL_MODEL}")
                return _ACTIVE
            except Exception as exc:  # noqa: BLE001 第三方库异常类型不稳定
                return _mark_failed(f"本地模型加载失败：{exc}")

        return _mark_failed(f"未知后端配置：{BACKEND}")


def backend_name() -> str:
    """当前生效的后端：local / api / none。"""
    return _init()


def available() -> bool:
    return _init() != BACKEND_NONE


def _encode(backend: str, texts: list[str]) -> list[list[float]]:
    if backend == BACKEND_LOCAL:
        return [list(v) for v in _MODEL.embed(texts)]
    if backend == BACKEND_API:
        return _embed_api(texts)
    raise RuntimeError(f"未知后端：{backend}")


def embed(texts) -> list[tuple[float, ...]] | None:
    """返回与输入等长的向量列表；后端不可用时返回 None。"""
    items = [str(t or "") for t in (texts or [])]
    if not items:
        return []
    backend = _init()
    if backend == BACKEND_NONE:
        return None
    with _LOCK:
        missing = [t for t in dict.fromkeys(items) if t not in _CACHE]
        if missing:
            try:
                vecs = _encode(backend, missing)
            except Exception as exc:  # noqa: BLE001 推理异常一律降级
                _mark_failed(f"推理失败：{exc}")
                return None
            if len(vecs) != len(missing):
                _mark_failed(f"向量数量不匹配：{len(vecs)} != {len(missing)}")
                return None
            for text, vec in zip(missing, vecs, strict=False):
                _CACHE[text] = tuple(float(x) for x in vec)
            while len(_CACHE) > max(1, CACHE_SIZE):
                _CACHE.popitem(last=False)
        out: list[tuple[float, ...]] = []
        for text in items:
            _CACHE.move_to_end(text)
            out.append(_CACHE[text])
        return out


def cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def warmup_async() -> None:
    """后台加载模型，避免首条用户消息被模型加载阻塞。"""
    if BACKEND == BACKEND_NONE:
        return
    threading.Thread(target=_init, name="embed-warmup", daemon=True).start()


def warmup_sync() -> str:
    """同步加载模型并返回实际后端。

    供启动阶段使用：监听开始前的 backend 固定下来，避免首条消息走 n-gram、
    预热后走 embedding 导致同一问题的判定阈值跳变。
    """
    return _init()


def reset() -> None:
    """清空缓存与初始化状态（仅供测试使用）。"""
    global _MODEL, _ACTIVE, _FAILED, _FAILED_AT
    with _LOCK:
        _MODEL = None
        _ACTIVE = None
        _FAILED = False
        _FAILED_AT = 0.0
        _CACHE.clear()
