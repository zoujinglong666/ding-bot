# -*- coding: utf-8 -*-
"""Jev（TypeSafe AI System One）决策模型封装。

Jev 只输出带校准概率的结构化判定（Choice / Noul / Score），不生成自由文本。
本模块原则：未配置密钥、调用失败、超时一律返回 None（fail-open），
既有 LLM 决策链路原样保留，不会因为引入 Jev 而阻塞主流程。

通道：默认走 OpenRouter（复用项目已有 OPENROUTER_API_KEY，国内可达）；
也可设 JEV_PROVIDER=typesafe 走 TypeSafe 官方 API（需 TYPESAFE_API_KEY）。
"""
from __future__ import annotations

import os
import time
from typing import Any

from typesafe_sdk import AsyncTypeSafeClient, Choice, Noul, Score

_OPENROUTER_BASE = "https://openrouter.ai/api"
_TYPESAFE_BASE = "https://api.typesafe.ai"

_block_until = 0.0


def is_cooling() -> bool:
    return time.time() < _block_until


def reset_cooldown() -> None:
    """仅供测试与运维手动复位。"""
    global _block_until
    _block_until = 0.0


def _cool(exc: Exception) -> None:
    """鉴权/额度问题长冷却，避免每条消息都发一次注定失败的请求。"""
    global _block_until
    text = str(exc).lower()
    auth_issue = any(k in text for k in (
        "401", "402", "403", "insufficient", "credit", "unauthorized", "payment"))
    seconds = 600 if auth_issue else 60
    _block_until = time.time() + seconds
    print(f"[JEV] 失败后冷却 {seconds}s（期间自动回落原决策链路）")


def _cfg(name: str, default: str = "") -> str:
    return str(os.getenv(name) or default or "").strip()


def provider() -> str:
    return _cfg("JEV_PROVIDER", "openrouter").lower()


def api_key() -> str:
    """OpenRouter 通道复用项目已有密钥；TypeSafe 通道用专用密钥。"""
    if provider() == "typesafe":
        return _cfg("TYPESAFE_API_KEY")
    return _cfg("OPENROUTER_API_KEY") or _cfg("TYPESAFE_API_KEY")


def enabled() -> bool:
    mode = _cfg("JEV_ENABLED", "auto").lower()
    if mode in ("0", "false", "off"):
        return False
    if mode in ("1", "true", "on"):
        return True
    return bool(api_key())  # auto：有可用密钥才启用


def base_url() -> str:
    return _cfg("JEV_BASE_URL") or (
        _TYPESAFE_BASE if provider() == "typesafe" else _OPENROUTER_BASE)


def model() -> str:
    default = "jev-latest" if provider() == "typesafe" else "typesafe/jev-1.13"
    return _cfg("JEV_MODEL", default)


def timeout() -> float:
    try:
        return max(0.5, float(_cfg("JEV_TIMEOUT", "3")))
    except (TypeError, ValueError):
        return 3.0


def _answer(resp: Any, name: str) -> Any:
    answers = getattr(resp, "answers", None) or {}
    return answers.get(name) if isinstance(answers, dict) else None


async def _system_one(state: str, questions: dict, name: str) -> Any:
    if not enabled() or is_cooling():
        return None
    key = api_key()
    if not key:
        return None
    try:
        async with AsyncTypeSafeClient(
                api_key=key, base_url=base_url(), timeout=timeout()) as client:
            return await client.system_one(
                state=state, questions=questions, model=model())
    except Exception as e:
        print(f"[JEV] {name} 调用失败降级: {type(e).__name__}: {str(e)[:160]}")
        _cool(e)
        return None


async def jev_choice(state: str, question: str,
                     criteria: dict[str, str], name: str = "decision") -> dict | None:
    """从给定选项中选一个，返回 {choice, confidence, probabilities}。"""
    resp = await _system_one(
        state, {name: Choice(instructions=question, criteria=criteria)}, name)
    ans = _answer(resp, name)
    if ans is None:
        return None
    choice = getattr(ans, "choice", None)
    if not choice:
        return None
    return {
        "choice": str(choice),
        "confidence": float(getattr(ans, "confidence", 0.0) or 0.0),
        "probabilities": dict(getattr(ans, "probabilities", {}) or {}),
    }


async def jev_noul(state: str, question: str,
                   name: str = "check") -> float | None:
    """是非判断，返回 P(true)，0~1；失败返回 None。"""
    resp = await _system_one(
        state, {name: Noul(instructions=question)}, name)
    ans = _answer(resp, name)
    if ans is None:
        return None
    value = getattr(ans, "noul", None)
    return float(value) if value is not None else None


async def jev_score(state: str, question: str,
                    levels: list[str], name: str = "score") -> float | None:
    """按有序等级打分，返回概率加权分数；失败返回 None。"""
    if not levels:
        return None
    resp = await _system_one(
        state, {name: Score(instructions=question, criteria=levels)}, name)
    ans = _answer(resp, name)
    if ans is None:
        return None
    value = getattr(ans, "score", None)
    return float(value) if value is not None else None
