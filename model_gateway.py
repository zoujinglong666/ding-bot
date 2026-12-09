# -*- coding: utf-8 -*-
"""模型网关：单一 provider —— 硅基流动 SiliconFlow（OpenAI 兼容接口）。

变更记录（2026-12-08）：
- 原 Agnes 主模型 + OpenRouter 备用 → 智谱 GLM-4.7-Flash → 硅基流动。
  智谱免费池实测约 50% 请求撞 1305「访问量过大」（间隔 6s 也无改善），
  换成硅基流动；仍保持「只有一个 provider」，不做静默切换。

设计约束：
- 调用方统一走 `ai_client.chat.completions.create(...)`，本模块只替换对象，不动调用点；
- 只保留一个模型：多 provider 会让「这句到底是谁答的」不可追溯，
  429/超时的故障归属也会变模糊；
- 429/超时不做跨境切换，统一由 reply_bot 的 rate_limit / model_error 策略处理
  （对用户如实说明，而不是偷偷换一个模型继续答）；
- 图片/视频生成仍在 media_tools，走独立的 media_base()，不跟随对话模型切换。

环境变量：
- LLM_API_KEY      硅基流动 API Key（https://cloud.siliconflow.cn/account/ak）
- LLM_BASE_URL     默认 https://api.siliconflow.cn/v1
- LLM_MODEL        默认 deepseek-ai/DeepSeek-V4-Flash（文档示例模型，可按需换）
- LLM_THINKING     1 时开思考链（请求体 enable_thinking=true），默认关闭保延迟
- LLM_RETRY_MAX    503/超时等可重试错误的最大尝试次数，默认 3
- MEDIA_BASE_URL   图片/视频生成的网关地址，默认沿用原 Agnes hub
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from typing import Any

from openai import AsyncOpenAI

DEFAULT_BASE = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4-Flash"
DEFAULT_MEDIA_BASE = "https://apihub.agnes-ai.com/v1"
DEFAULT_IMAGE_MODEL = "agnes-image-2.1-flash"
DEFAULT_VIDEO_MODEL = "agnes-video-2.5-flash"


def _cfg(name: str, default: str = "") -> str:
    # 环境变量存在但留空时按未配置处理，避免空串覆盖下面的默认值。
    return str(os.getenv(name) or default or "").strip()


def api_key() -> str:
    return _cfg("LLM_API_KEY")


def primary_base() -> str:
    return _cfg("LLM_BASE_URL", DEFAULT_BASE)


def primary_model() -> str:
    return _cfg("LLM_MODEL", DEFAULT_MODEL)


def image_model() -> str:
    return _cfg("MEDIA_IMAGE_MODEL", DEFAULT_IMAGE_MODEL)


def video_model() -> str:
    return _cfg("MEDIA_VIDEO_MODEL", DEFAULT_VIDEO_MODEL)


def media_base() -> str:
    """图片/视频生成网关：与对话模型解耦，切换对话模型不会打断出图/出视频。"""
    return _cfg("MEDIA_BASE_URL", DEFAULT_MEDIA_BASE)


def thinking_enabled() -> bool:
    return _cfg("LLM_THINKING", "0") != "0"


def _with_thinking(kwargs: dict) -> dict:
    """思考链开关：硅基流动是请求体顶层布尔参数 enable_thinking，默认 false。

    注意：openai SDK 会校验关键字参数，非标准字段必须走 extra_body 透传，
    直接写 enable_thinking=... 会抛 TypeError（实测）。
    仍显式传值：供应商改默认值后思维 token 会吃掉 max_tokens（智谱那颗就是
    默认开思考，max_tokens=200 全被 reasoning 吃光、content 为空）。
    """
    out = dict(kwargs)
    raw = out.get("extra_body")
    extra = dict(raw) if isinstance(raw, dict) else {}
    extra.setdefault("enable_thinking", thinking_enabled())
    out["extra_body"] = extra
    return out


def _is_transient_busy(exc: BaseException) -> bool:
    """只重试「平台过载/连接抖动」；429 属 TPM 配额，重试无效，交给上层限流策略。"""
    text = str(exc or "").lower()
    if "503" in text or "overloaded" in text or "50505" in text:
        return True
    name = type(exc).__name__
    return "Connection" in name or "Timeout" in name or "timed out" in text


async def _create_with_retry(client: Any, *, model: str, messages: Any,
                            kwargs: dict) -> Any:
    # 503 Model service overloaded / 连接抖动：短暂重试 3 次即可，累计最多约 3s。
    attempts = max(1, int(_cfg("LLM_RETRY_MAX", "3") or 3))
    backoff = float(_cfg("LLM_RETRY_BACKOFF", "0.8") or 0.8)
    for i in range(attempts):
        try:
            return await client.chat.completions.create(
                model=model, messages=messages, **_with_thinking(kwargs))
        except Exception as exc:
            if i == attempts - 1 or not _is_transient_busy(exc):
                raise
            print(f"[MODEL] 平台拥塞（第 {i + 1} 次），{backoff * (i + 1):.1f}s 后重试")
            await asyncio.sleep(backoff * (i + 1))


def assistant_message(response: Any) -> dict:
    """从 SDK 响应提取可回传的 assistant 消息（保留思考内容，便于多轮衔接）。"""
    try:
        msg = response.choices[0].message
    except (AttributeError, IndexError, TypeError):
        return {}
    out = {"role": "assistant", "content": getattr(msg, "content", None)}
    extra = getattr(msg, "model_extra", None)
    if isinstance(extra, dict):
        for key in ("reasoning_content", "reasoning_details"):
            if extra.get(key):
                out[key] = extra[key]
    return out


class _Completions:
    def __init__(self, gateway: ModelClient) -> None:
        self._gateway = gateway

    async def create(self, *, model: str | None = None,
                     messages: Any = None, **kwargs: Any) -> Any:
        client = self._gateway.primary
        if client is None:
            raise RuntimeError("模型不可用：未配置 LLM_API_KEY（智谱 GLM）")
        return await _create_with_retry(
            client, model=model or primary_model(), messages=messages, kwargs=kwargs)


class ModelClient:
    """保持 ai_client.chat.completions.create(...) 调用形式不变。"""

    def __init__(self, *, primary: Any = None) -> None:
        if primary is not None:
            self.primary = primary
        else:
            key = api_key()
            self.primary = AsyncOpenAI(
                api_key=key,
                base_url=primary_base(),
                timeout=float(_cfg("LLM_TIMEOUT_SECONDS", "60") or 60),
                max_retries=0,      # 重试策略统一由上层决定（限流/故障要如实告知用户）
            ) if key else None
        self.chat = SimpleNamespace(completions=_Completions(self))

    @property
    def configured(self) -> bool:
        return self.primary is not None


# 兼容旧引用名（历史代码/测试仍按 DualModelClient 导入）
DualModelClient = ModelClient
