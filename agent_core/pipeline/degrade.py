# -*- coding: utf-8 -*-
"""降级裁决：模型链路失败时该发什么、为什么。

唯一判据只在这里（I3「故障必告」）：
- 429 限流 → 固定话术，说明固定命令仍可用；
- 超时/连接/网关 → 模型异常话术，明确告知并让用户重试；
- 其它异常 → 通用兜底话术。

`reply_bot` 只调用 `classify_failure`，不再在各分支重复判异常类型。
"""
from __future__ import annotations

import asyncio

from agent_core.pipeline.decision import DEGRADE, Decision

RATE_LIMIT_ANSWER = ("模型额度暂时用尽（429 限流）。构建、查构建日志等固定命令仍可用；"
                     "纯问答大约 1 分钟后恢复，或升级套餐/更换 API Key 🙏")

# 回答模型硬故障（超时/连接中断，非 429）统一话术：
# 这类问题必须模型作答，模型不可达时必须明确告知，不能拿降级结果冒充答案（2026-12-08 红包事故）。
MODEL_ERROR_ANSWER = ("⚠️ 这个问题需要模型来答，但模型服务这次异常（{reason}）。"
                      "为了不给你一个错误答案，我先停在这里，稍后再 @ 我一次试试；"
                      "查群成员、构建状态这类固定命令不受影响 🙏")

GENERIC_ANSWER = "AI 开小差了，稍后再 @ 我一次吧 🙏"


def is_rate_limit(exc: BaseException | None) -> bool:
    s = str(exc or "").lower()
    return "429" in s or "rate limit" in s


def model_error_brief(exc: BaseException | None) -> str:
    """把模型异常压缩成一句用户能懂的原因。"""
    if is_rate_limit(exc):
        return "接口限流(429)"
    name = type(exc).__name__ if exc is not None else "Exception"
    if "Timeout" in name or "timeout" in name.lower():
        return "模型响应超时"
    if "Connection" in name:
        return "模型连接中断"
    if "RateLimit" in name or "Quota" in name:
        return "模型额度受限"
    return f"模型调用失败（{name}）"


def looks_like_model_error(exc: BaseException | None) -> bool:
    """粗判异常是否来自模型链路（网络/超时/网关），用于决定是否说「模型异常」。"""
    if exc is None:
        return False
    if is_rate_limit(exc) or isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    name = type(exc).__name__
    if any(t in name for t in ("APIConnection", "APIError", "APITimeout",
                               "RateLimit", "Timeout", "Connection")):
        return True
    s = str(exc).lower()
    return any(k in s for k in ("connection error", "timed out", "timeout", "rate limit"))


def decide_failure(exc: BaseException | None) -> Decision:
    """模型失败 → 降级裁决（话术 + 原因）。这是「降级」这一类裁决的唯一入口。"""
    if is_rate_limit(exc):
        return Decision(DEGRADE, answer=RATE_LIMIT_ANSWER, tag="DEGRADE",
                        reason="rate_limit")
    if looks_like_model_error(exc):
        reason = model_error_brief(exc)
        return Decision(DEGRADE, answer=MODEL_ERROR_ANSWER.format(reason=reason),
                        tag="DEGRADE", reason=reason)
    return Decision(DEGRADE, answer=GENERIC_ANSWER, tag="DEGRADE", reason="unknown")


def classify_failure(exc: BaseException | None) -> str:
    """兼容文本调用方：降级裁决的话术部分。"""
    return decide_failure(exc).answer
