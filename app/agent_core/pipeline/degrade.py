# -*- coding: utf-8 -*-
"""降级裁决：模型链路失败时该发什么、为什么。

唯一判据只在这里（I3「故障必告」）：
- 429 限流 → 固定话术，说明固定命令仍可用；
- 超时/连接/网关 → 模型异常话术，明确告知并让用户重试；
- 其它异常 → 通用兜底话术。

`reply_bot` 只调用 `decide_failure` / `error_text` / `failure_text`，
不再在各分支重复判异常类型，也不自己拼接异常话术。
"""
from __future__ import annotations

import asyncio
import re

from app.agent_core.pipeline.decision import DEGRADE, Decision

RATE_LIMIT_ANSWER = ("模型额度暂时用尽（429 限流）。构建、查构建日志等固定命令仍可用；"
                     "纯问答大约 1 分钟后恢复，或升级套餐/更换 API Key 🙏")

# 402 / 余额不足：账户级硬故障，重试不会恢复，必须如实告诉用户并提醒管理员充值。
BILLING_ANSWER = ("⚠️ 模型服务账户余额不足（402），意图识别与问答暂时不可用。"
                  "请在模型服务商控制台充值，或更换 .env 里的 LLM_API_KEY 后重启服务；"
                  "查群成员、构建状态、打卡等固定命令不受影响 🙏")

# 回答模型硬故障（超时/连接中断，非 429）统一话术：
# 这类问题必须模型作答，模型不可达时必须明确告知，不能拿降级结果冒充答案（2026-12-08 红包事故）。
MODEL_ERROR_ANSWER = ("⚠️ 这个问题需要模型来答，但模型服务这次异常（{reason}）。"
                      "为了不给你一个错误答案，我先停在这里，稍后再 @ 我一次试试；"
                      "查群成员、构建状态这类固定命令不受影响 🙏")

GENERIC_ANSWER = "AI 开小差了，稍后再 @ 我一次吧 🙏"

# 可选辅助模型调用：失败/超时时业务本来就有确定性降级（工具路由 fail-open、
# 群消息重排退回字面排序），不应记成用户可见的「模型异常」，也不该在日志面板
# 里算作红色错误。唯一分类口径；reply_bot 与日志面板共用。
OPTIONAL_MODEL_PURPOSES = frozenset({"tool_choice", "rag_rerank", "self_repair"})


def is_rate_limit(exc: BaseException | None) -> bool:
    s = str(exc or "").lower()
    return "429" in s or "rate limit" in s


def is_billing_error(exc: BaseException | None) -> bool:
    """模型服务账户余额不足（402 / insufficient balance / code 30001）。

    账户级故障：重试、切换同账号下的模型都无法恢复，必须明确告知管理员充值或换 Key。
    """
    s = str(exc or "").lower()
    if "insufficient" in s and ("balance" in s or "quota" in s):
        return True
    if "30001" in s and ("余额" in s or "402" in s or "balance" in s):
        return True
    return "402" in s and any(k in s for k in ("balance", "insufficient", "余额", "credit"))


def model_error_brief(exc: BaseException | None) -> str:
    """把模型异常压缩成一句用户能懂的原因。"""
    if is_billing_error(exc):
        return "模型服务账户余额不足（402）"
    if is_rate_limit(exc):
        return "接口限流(429)"
    name = type(exc).__name__ if exc is not None else "Exception"
    if "Timeout" in name or "timeout" in name.lower():
        return "模型响应超时"
    if "Connection" in name:
        return "模型连接中断"
    if "RateLimit" in name or "Quota" in name:
        return "模型额度受限"
    match = re.search(r"error code:\s*(\d{3})", str(exc or ""), re.I)
    if match and match.group(1).startswith("5"):
        return f"模型服务暂时不可用（{match.group(1)}）"
    return f"模型调用失败（{name}）"


def looks_like_model_error(exc: BaseException | None) -> bool:
    """粗判异常是否来自模型链路（网络/超时/网关），用于决定是否说「模型异常」。"""
    if exc is None:
        return False
    if is_rate_limit(exc) or isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    name = type(exc).__name__
    if any(t in name for t in ("APIConnection", "APIError", "APIStatusError",
                               "InternalServerError", "APITimeout",
                               "RateLimit", "Timeout", "Connection")):
        return True
    s = str(exc).lower()
    if re.search(r"error code:\s*5\d{2}", s):
        return True
    return any(k in s for k in ("connection error", "timed out", "timeout",
                                "rate limit", "engine is not available",
                                "temporarily unavailable"))


def decide_failure(exc: BaseException | None) -> Decision:
    """模型失败 → 降级裁决（话术 + 原因）。这是「降级」这一类裁决的唯一入口。"""
    if is_billing_error(exc):
        return Decision(DEGRADE, answer=BILLING_ANSWER, tag="DEGRADE",
                        reason="billing")
    if is_rate_limit(exc):
        return Decision(DEGRADE, answer=RATE_LIMIT_ANSWER, tag="DEGRADE",
                        reason="rate_limit")
    if looks_like_model_error(exc):
        reason = model_error_brief(exc)
        return Decision(DEGRADE, answer=MODEL_ERROR_ANSWER.format(reason=reason),
                        tag="DEGRADE", reason=reason)
    return Decision(DEGRADE, answer=GENERIC_ANSWER, tag="DEGRADE", reason="unknown")


def error_text(reason: str) -> str:
    """已有原因字符串（短冷却记录/模型返回的失败原因）→ 对外说明。

    话术拼接只在这里：任何分支想告诉用户「模型这次异常」都必须经它，
    否则模板参数会各写一份，迟早出现两套口径。
    """
    return MODEL_ERROR_ANSWER.format(reason=str(reason or "模型无响应"))


def failure_text(exc: BaseException | None) -> str:
    """模型链路异常 → 对外说明；非模型链路异常返回空串。

    供「一条消息里的子任务/创作类回答」复用：这些场景不适合回整段降级话术，
    但「这算不算模型失败、原因是什么」必须与主链同一判据。
    """
    if not looks_like_model_error(exc):
        return ""
    return error_text(model_error_brief(exc))


def failure_reason(exc: BaseException | None) -> str:
    """异常 → 一句用户能懂的原因（唯一实现）。"""
    return model_error_brief(exc)


def classify_failure(exc: BaseException | None) -> str:
    """兼容文本调用方：降级裁决的话术部分。"""
    return decide_failure(exc).answer
