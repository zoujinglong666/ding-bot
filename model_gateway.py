# -*- coding: utf-8 -*-
"""双模型网关：主模型 429 时自动切备用模型，对调用方保持 AsyncOpenAI 接口。

设计约束：
- reply_bot.py 里多处 ai_client.chat.completions.create(...)，调用点全部不改；
  本模块只替换 ai_client 对象，用相同的属性链转发。
- messages 原样透传：assistant.reasoning_details 等 OpenRouter 推理字段不被过滤，
  多轮对话可延续推理链。
- 主模型 429 → 同一次请求内立即切备用模型，用户无感；
  备用未配置或同样失败 → 异常原样上抛，交给既有熔断与规则兜底处理。
"""
from __future__ import annotations

import os
import time
from types import SimpleNamespace
from typing import Any

from openai import AsyncOpenAI

DEFAULT_PRIMARY_BASE = "https://apihub.agnes-ai.com/v1"
DEFAULT_BACKUP_BASE = "https://openrouter.ai/api/v1"
DEFAULT_BACKUP_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
DEFAULT_PRIMARY_MODEL = "agnes-3.0-flash"
DEFAULT_IMAGE_MODEL = "agnes-image-2.1-flash"
DEFAULT_VIDEO_MODEL = "agnes-video-2.5-flash"


def _cfg(name: str, default: str = "") -> str:
    # 环境变量存在但留空时按未配置处理，避免空串覆盖下面的默认值。
    return str(os.getenv(name) or default or "").strip()


def primary_base() -> str:
    return _cfg("AGNES_BASE_URL", DEFAULT_PRIMARY_BASE)


def primary_model() -> str:
    return _cfg("AGNES_MODEL", DEFAULT_PRIMARY_MODEL)


def image_model() -> str:
    return _cfg("AGNES_IMAGE_MODEL", DEFAULT_IMAGE_MODEL)


def video_model() -> str:
    return _cfg("AGNES_VIDEO_MODEL", DEFAULT_VIDEO_MODEL)


def backup_model() -> str:
    return _cfg("OPENROUTER_MODEL", DEFAULT_BACKUP_MODEL)


def _is_rate_limit(exc: BaseException) -> bool:
    text = str(exc or "").lower()
    return ("429" in text or "rate limit" in text
            or "ratelimit" in text or "too many requests" in text)


_primary_block_until = 0.0
_backup_block_until = 0.0


def primary_is_cooling() -> bool:
    return time.time() < _primary_block_until


def backup_is_cooling() -> bool:
    return time.time() < _backup_block_until


def _cool_primary(seconds: int) -> None:
    global _primary_block_until
    _primary_block_until = time.time() + max(1, seconds)
    print(f"[MODEL] 主模型限流，冷却 {seconds}s，期间直接走备用模型")


def _reset_wait_seconds(exc: BaseException, default: int) -> int:
    """从 429 响应头读 X-RateLimit-Reset（秒或毫秒 epoch），等到额度重置。

    免费模型每日额度耗尽时，固定冷却 60s 会让同一天反复发请求拿 429。
    上限 6h，防止响应头异常导致整天不可用。
    """
    text = str(exc or "").lower()
    if "free-models-per-day" not in text and "daily" not in text:
        return default
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    reset = None
    try:
        reset = headers.get("x-ratelimit-reset") or headers.get("X-RateLimit-Reset")
    except (AttributeError, TypeError):
        return default
    if not reset:
        return default
    try:
        value = float(reset)
        if value > 1e12:
            value /= 1000.0
        wait = int(value - time.time()) + 5
        if wait > 0:
            return min(wait, 6 * 3600)
    except (TypeError, ValueError, OverflowError):
        pass
    return default


def _cool_backup(exc: BaseException) -> None:
    """备用模型独立冷却：每日额度耗尽时等到重置，不牵连主模型。"""
    global _backup_block_until
    default = int(_cfg("MODEL_COOLDOWN_SECONDS", "60") or 60)
    wait = _reset_wait_seconds(exc, default)
    _backup_block_until = time.time() + max(1, wait)
    print(f"[MODEL] 备用模型限流，冷却 {wait}s（期间只用主模型）")


def reset_cooldown() -> None:
    """仅供测试与运维手动复位。"""
    global _primary_block_until, _backup_block_until
    _primary_block_until = 0.0
    _backup_block_until = 0.0


def _pass_through_messages(messages: Any) -> Any:
    """OpenRouter 多轮推理要求 assistant.reasoning_details 原样回传。

    这里只做浅拷贝，显式声明「不过滤任何字段」，防止后续维护时误删推理字段。
    """
    if not isinstance(messages, list):
        return messages
    return [dict(row) if isinstance(row, dict) else row for row in messages]


def _backup_kwargs(kwargs: dict) -> dict:
    """给备用模型开启 reasoning；额外字段走 SDK 的 extra_body 透传到请求顶层。"""
    out = dict(kwargs)
    if _cfg("OPENROUTER_REASONING", "1") != "0":
        raw = out.get("extra_body")
        extra = dict(raw) if isinstance(raw, dict) else {}
        extra.setdefault("reasoning", {"enabled": True})
        out["extra_body"] = extra
    return out


def assistant_message(response: Any) -> dict:
    """从 SDK 响应提取可回传的 assistant 消息，保留 reasoning_details。

    OpenRouter 的推理字段在 OpenAI SDK 对象中位于 model_extra；
    多轮推理时须原样带回，否则第二轮会从零开始推。
    """
    try:
        msg = response.choices[0].message
    except (AttributeError, IndexError, TypeError):
        return {}
    out = {"role": "assistant", "content": getattr(msg, "content", None)}
    extra = getattr(msg, "model_extra", None)
    if isinstance(extra, dict) and "reasoning_details" in extra:
        out["reasoning_details"] = extra["reasoning_details"]
    return out


class _FailoverCompletions:
    def __init__(self, gateway: "DualModelClient"):
        self._gateway = gateway

    async def create(self, *, model: str | None = None,
                     messages: Any = None, **kwargs: Any) -> Any:
        gw = self._gateway
        failover_on = _cfg("FAILOVER_ENABLED", "1") != "0"
        if gw.primary and not primary_is_cooling():
            try:
                return await gw.primary.chat.completions.create(
                    model=model or primary_model(), messages=messages, **kwargs)
            except Exception as exc:
                if not _is_rate_limit(exc) or not gw.backup or not failover_on:
                    raise
                _cool_primary(int(_cfg("MODEL_COOLDOWN_SECONDS", "60") or 60))
                print(f"[MODEL] 主模型 429，切换备用: {gw.backup_model}")
        if not gw.backup:
            raise RuntimeError("模型不可用：主模型限流且未配置 OPENROUTER_API_KEY")
        if backup_is_cooling():
            raise RuntimeError("模型不可用：主模型限流冷却中，备用模型额度已用尽")
        try:
            return await gw.backup.chat.completions.create(
                model=gw.backup_model,
                messages=_pass_through_messages(messages),
                **_backup_kwargs(kwargs),
            )
        except Exception as exc:
            if _is_rate_limit(exc):
                # 备用模型独立冷却。此前 reply_bot 层的长冷却会连带封停主模型，
                # 让主模型恢复后仍不可用（实测 7204s）。
                _cool_backup(exc)
            raise


_UNSET = object()


class DualModelClient:
    """保持 ai_client.chat.completions.create(...) 调用形式不变。"""

    def __init__(self, *, primary: Any = _UNSET, backup: Any = _UNSET) -> None:
        self.backup_model = backup_model()
        if primary is not _UNSET:
            self.primary = primary
        else:
            key = _cfg("AGNES_API_KEY")
            self.primary = AsyncOpenAI(
                api_key=key,
                base_url=_cfg("AGNES_BASE_URL", DEFAULT_PRIMARY_BASE),
                timeout=60.0, max_retries=1,
            ) if key else None
        if backup is not _UNSET:
            self.backup = backup
        else:
            key = _cfg("OPENROUTER_API_KEY")
            self.backup = AsyncOpenAI(
                api_key=key,
                base_url=_cfg("OPENROUTER_BASE_URL", DEFAULT_BACKUP_BASE),
                # 550B 推理模型首 token 较慢，给足预算，重试交给网关控制。
                timeout=120.0, max_retries=0,
            ) if key else None
        self.chat = SimpleNamespace(completions=_FailoverCompletions(self))

    @property
    def using_backup(self) -> bool:
        return bool(self.backup and (not self.primary or primary_is_cooling()))
