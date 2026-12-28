# -*- coding: utf-8 -*-
"""模型网关：单一 provider —— 硅基流动 SiliconFlow（OpenAI 兼容接口）。

变更记录：
- 2026-12-09：主模型 deepseek-ai/DeepSeek-V4-Flash → THUDM/GLM-Z1-9B-0414；
  意图识别继续走独立模型 Qwen/Qwen3-8B。两者同一 provider，仍只有一个网关。
  同类模型改为「模型链」（LLM_MODELS / INTENT_MODELS）：链内前一个不可用时按序切换，
  可配置任意多个；切换仅在网关一处发生，并通过回调写入 trace，不做静默降级。
- 2026-12-08：原 Agnes 主模型 + OpenRouter 备用 → 智谱 GLM-4.7-Flash → 硅基流动。
  智谱免费池实测约 50% 请求撞 1305「访问量过大」（间隔 6s 也无改善），
  换成硅基流动；仍保持「只有一个 provider」，不做静默切换。

设计约束：
- 调用方统一走 `ai_client.chat.completions.create(...)`，本模块只替换对象，不动调用点；
- 仍是单一 provider（硅基流动），模型链里的候选也全部来自同一网关；
  「这句到底是谁答的」通过 failover 回调写入 trace，不做静默降级；
- 故障切换只发生在网关一处：`chain_for()` 决定候选链，`create_with_failover()` 按序尝试；
  上层 reply_bot 的 rate_limit / model_error 策略保持不变（链内全灭仍如实告知用户）；
- 图片生成走 SenseNova（token.sensenova.cn），视频生成仍走 Agnes media_base()；
  两者都在 media_tools，不跟随对话模型切换。

环境变量：
- LLM_API_KEY      硅基流动 API Key（https://cloud.siliconflow.cn/account/ak）
- LLM_BASE_URL     默认 https://api.siliconflow.cn/v1
- LLM_MODELS       主力模型链，逗号分隔，前一个不可用按序切下一个；未配置时退化为 LLM_MODEL
- LLM_MODEL        主力模型（模型链的首项），默认 THUDM/GLM-Z1-9B-0414
- INTENT_MODELS    意图识别模型链，逗号分隔；未配置时退化为 INTENT_MODEL
- INTENT_MODEL     意图识别专用模型，默认 Qwen/Qwen3-8B；只影响 classify_intent_llm
- LLM_THINKING     1 时开思考链（请求体 enable_thinking=true），作用于主模型
- INTENT_THINKING  意图识别思考链开关，默认 0；与 LLM_THINKING 解耦，避免分类被推理拖慢
- LLM_ATTEMPT_TIMEOUT 模型链中单个候选的超时秒数（默认 20）；超时后切下一个而非等外层取消
- INTENT_ATTEMPT_TIMEOUT 意图链单个候选的超时秒数（默认 8）；实测正常 3s、卡死 15s+
- INTENT_TIMEOUT  意图链总预算的基准（默认 15），总预算 = 基准 × 候选数
- LLM_RETRY_MAX    502/503/504/超时/连接抖动等可重试错误的最大尝试次数，默认 3
- MEDIA_BASE_URL      视频生成网关地址，默认沿用原 Agnes hub
- SENSENOVA_IMAGE_MODEL 生图模型，默认 sensenova-u1.6-lite（SenseNova U 系列）
生图端点/密钥复用 SENSENOVA_BASE_URL / SENSENOVA_API_KEY（见 vision_tools）。
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import time
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from openai import AsyncOpenAI

from app.agent_core.journal import emit as journal_emit

DEFAULT_BASE = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "THUDM/GLM-Z1-9B-0414"
# 意图识别专用模型：与主对话模型解耦，便于用小模型压低分类延迟/成本。
# 仍是同一 provider（硅基流动 OpenAI 兼容端点），不引入第二个网关。
DEFAULT_INTENT_MODEL = "Qwen/Qwen3-8B"
DEFAULT_MEDIA_BASE = "https://apihub.agnes-ai.com/v1"
# 生图已切到 SenseNova U 系列（兼容 OpenAI /v1/images/generations）。
# 通用文生图选 u1.6-lite（/v1/models 实际可用的最新通用模型；旧 u1.5-lite 已下线，
# 继续用会返回 model is not found，见 2026-12-28 t0e8204d2）。
DEFAULT_IMAGE_MODEL = "sensenova-u1.6-lite"
DEFAULT_VIDEO_MODEL = "agnes-video-2.5-flash"


def _cfg(name: str, default: str = "") -> str:
    # 环境变量存在但留空时按未配置处理，避免空串覆盖下面的默认值。
    return str(os.getenv(name) or default or "").strip()


def api_key() -> str:
    return _cfg("LLM_API_KEY")


def primary_base() -> str:
    return _cfg("LLM_BASE_URL", DEFAULT_BASE)


def _model_chain(multi_key: str, single_key: str, default: str) -> list[str]:
    """读取模型链：复数变量优先，逗号/中文逗号分隔；未配置时退化成单项。"""
    raw = _cfg(multi_key)
    if raw:
        parts = [p.strip() for p in raw.replace("，", ",").split(",") if p.strip()]
        if parts:
            return list(dict.fromkeys(parts))
    return [_cfg(single_key, default)]


def primary_models() -> list[str]:
    return _model_chain("LLM_MODELS", "LLM_MODEL", DEFAULT_MODEL)


def intent_models() -> list[str]:
    return _model_chain("INTENT_MODELS", "INTENT_MODEL", DEFAULT_INTENT_MODEL)


def primary_model() -> str:
    """主力模型（链首），供日志/显式指定使用；实际调用由 chain_for 展开整条链。"""
    return primary_models()[0]


def intent_model() -> str:
    """意图识别模型（链首），默认 Qwen/Qwen3-8B。"""
    return intent_models()[0]


def chain_for(model: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """把调用方传入的 model 解析成候选链。

    调用方仍旧传单个模型名（AGNES_MODEL / INTENT_MODEL），这里按链首身份自动展开，
    因此几十处 create(...) 调用点无需改动。显式传入不在任何链内的模型名时保持单项，
    视为调用方主动指定，不做故障切换。
    """
    if isinstance(model, (list, tuple)):
        out = [str(m).strip() for m in model if str(m).strip()]
        return out or primary_models()
    if not model:
        return primary_models()
    for chain in (primary_models(), intent_models()):
        if chain and model == chain[0]:
            return list(chain)
    return [model]


def image_model() -> str:
    """生图模型（SenseNova）。

    不再读取旧的 MEDIA_IMAGE_MODEL：生产 .env 里它曾是 Agnes 模型名，
    兼容别名会让「全部切到 SenseNova」在真实环境失效。需要换模型时配
    SENSENOVA_IMAGE_MODEL。
    """
    return _cfg("SENSENOVA_IMAGE_MODEL", DEFAULT_IMAGE_MODEL)


def image_base() -> str:
    """生图端点基址：复用 SenseNova 视觉的 base，与视频 Agnes 网关解耦。"""
    # 延迟引入避免与 vision_tools 形成导入环（两者都只依赖 os）。
    from app.tools.vision_tools import base_url
    return base_url()


def image_api_key() -> str:
    """生图鉴权：复用 SenseNova API Key，不再使用 AGNES_API_KEY。"""
    from app.tools.vision_tools import api_key
    return api_key()


def video_model() -> str:
    return _cfg("MEDIA_VIDEO_MODEL", DEFAULT_VIDEO_MODEL)


def media_base() -> str:
    """图片/视频生成网关：与对话模型解耦，切换对话模型不会打断出图/出视频。"""
    return _cfg("MEDIA_BASE_URL", DEFAULT_MEDIA_BASE)


def thinking_enabled() -> bool:
    return _cfg("LLM_THINKING", "0") != "0"


def intent_thinking_enabled() -> bool:
    """意图识别的思考链开关，默认关；主模型开思考不应拖慢结构化分类。"""
    return _cfg("INTENT_THINKING", "0") != "0"


def attempt_timeout(chain: list[str]) -> float:
    """模型链里单个候选的超时：意图链读 INTENT_TIMEOUT，其余读 LLM_ATTEMPT_TIMEOUT。

    必须小于调用方的整条链预算，卡住的候选才能由网关自己判超时并切下一个，
    而不是被外层 wait_for 连整条链一起取消（那样用户会收到弃权/兜底）。
    """
    is_intent = bool(chain) and chain == intent_models()
    key, default = (("INTENT_ATTEMPT_TIMEOUT", "8") if is_intent
                    else ("LLM_ATTEMPT_TIMEOUT", "20"))
    try:
        return max(1.0, float(_cfg(key, default) or default))
    except ValueError:
        return float(default)


def _with_thinking(kwargs: dict) -> dict:
    """思考链开关：同时兼容 enable_thinking 与 SenseNova/魔搭系 thinking.type，默认关。

    注意：openai SDK 会校验关键字参数，非标准字段必须走 extra_body 透传，
    直接写 enable_thinking=... 会抛 TypeError（实测）。
    2026-12-28 线上事故（t8491f9f5）：SenseNova 只认 `thinking: {"type": "disabled"}`，
    仅传 enable_thinking=false 时仍会思考；复杂问题把 max_tokens（planner 1200 /
    answer 2048）全耗在 reasoning 里，content 为空，用户只看到「模型返回空内容」。
    因此默认关闭时两个字段都显式传，开启时同步置 enabled，避免供应商默认值偷吃预算。
    """
    out = dict(kwargs)
    raw = out.get("extra_body")
    extra = dict(raw) if isinstance(raw, dict) else {}
    enabled = thinking_enabled()
    extra.setdefault("enable_thinking", enabled)
    extra.setdefault("thinking", {"type": "enabled" if enabled else "disabled"})
    out["extra_body"] = extra
    return out


def _is_transient_busy(exc: BaseException) -> bool:
    """只重试「平台过载/引擎临时不可用/连接抖动」；429 属 TPM 配额，重试无效，交给上层限流策略。

    SenseNova 在推理引擎临时不可用时返回 502
    `{'message': 'engine is not available temporarily', 'code': '502'}`；
    这类与 503 一样是短暂故障，单模型模式下若不重试会直接变成用户可见失败
    （2026-12-28 09:45 answer / 09:49 intent 两次真实 502 均未重试）。
    """
    text = str(exc or "").lower()
    if any(k in text for k in (
            "502", "503", "504", "overloaded", "50505",
            "engine is not available", "temporarily unavailable",
            "inference_error")):
        return True
    name = type(exc).__name__
    return "Connection" in name or "Timeout" in name or "timed out" in text


_CALL_PURPOSE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "model_call_purpose", default="")


@contextlib.contextmanager
def purpose_scope(purpose: str):
    """给当前上下文里的模型调用标注用途（仅观测，不参与业务裁决）。"""
    token = _CALL_PURPOSE.set(str(purpose or ""))
    try:
        yield
    finally:
        _CALL_PURPOSE.reset(token)


def _field(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(name)
    value = getattr(obj, name, None)
    if value is None:
        extra = getattr(obj, "model_extra", None)
        if isinstance(extra, dict):
            value = extra.get(name)
    return value


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_usage(response: Any) -> dict[str, int]:
    """从供应商响应提取 token 用量（兼容对象/字典与缓存命中字段）。"""
    usage = _field(response, "usage")
    if usage is None:
        return {}
    prompt = _int_or_none(_field(usage, "prompt_tokens"))
    if prompt is None:
        prompt = _int_or_none(_field(usage, "input_tokens"))
    completion = _int_or_none(_field(usage, "completion_tokens"))
    if completion is None:
        completion = _int_or_none(_field(usage, "output_tokens"))
    total = _int_or_none(_field(usage, "total_tokens"))
    cached = None
    details = _field(usage, "prompt_tokens_details")
    if details is not None:
        cached = _int_or_none(_field(details, "cached_tokens"))
    if cached is None:
        cached = _int_or_none(_field(usage, "prompt_cache_hit_tokens"))
    if cached is None:
        cached = _int_or_none(_field(usage, "cached_tokens"))
    out: dict[str, int] = {}
    for key, value in (("prompt_tokens", prompt),
                       ("completion_tokens", completion),
                       ("total_tokens", total),
                       ("cached_tokens", cached)):
        if value is not None:
            out[key] = value
    return out


def _response_model(response: Any) -> str:
    return str(_field(response, "model") or "")


def _response_text_chars(response: Any) -> int:
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        return 0
    return len(content) if isinstance(content, str) else 0


def _emit_model_called(*, purpose: str, chain: list[str], trace: dict,
                       started: float, response: Any,
                       error: BaseException | None) -> None:
    """模型调用的唯一观测点：成功/failover/失败都落一条 model.called。

    观测失败绝不能影响业务调用，所以整段吞异常；payload 只含结构化计数量，
    不写入 prompt/答案正文，避免隐私与日志膨胀。
    """
    try:
        payload = {
            "purpose": purpose or "chat",
            "model": _response_model(response) or trace.get("model")
                     or (chain[0] if chain else ""),
            "requested_model": chain[0] if chain else "",
            "latency_ms": max(0, int((time.monotonic() - started) * 1000)),
            "attempts": int(trace.get("attempts") or 0),
            "ok": error is None,
        }
        if response is not None:
            payload["chars"] = _response_text_chars(response)
            payload.update(extract_usage(response))
        failed = trace.get("failed_models") or []
        if failed:
            payload["failed_models"] = list(failed)
        if error is not None:
            payload["error_type"] = type(error).__name__
            payload["error"] = str(error)[:200]
            # 外层超时/回合取消会取消正在等待的模型请求：这不是模型链路故障，
            # 面板/诊断要能区分，避免把上层取消误报成「模型调用失败」。
            payload["cancelled"] = isinstance(error, asyncio.CancelledError)
        journal_emit("model.called", **payload)
    except Exception:
        pass


async def _create_with_retry(client: Any, *, model: str, messages: Any,
                            kwargs: dict, retry_transient: bool = True,
                            trace: dict | None = None) -> Any:
    # 单模型模式下 503/连接抖动短暂重试；模型链模式下直接切下一个，
    # 否则「卡住 → 重试 3 次」会把整条链预算吃光，用户又收到兜底。
    attempts = max(1, int(_cfg("LLM_RETRY_MAX", "3") or 3)) if retry_transient else 1
    backoff = float(_cfg("LLM_RETRY_BACKOFF", "0.8") or 0.8)
    for i in range(attempts):
        if trace is not None:
            trace["attempts"] = int(trace.get("attempts") or 0) + 1
        try:
            resp = await client.chat.completions.create(
                model=model, messages=messages, **_with_thinking(kwargs))
            if trace is not None:
                trace["model"] = model
            return resp
        except Exception as exc:
            if trace is not None:
                failed = trace.setdefault("failed_models", [])
                if not failed or failed[-1] != model:
                    failed.append(model)
            if i == attempts - 1 or not retry_transient or not _is_transient_busy(exc):
                raise
            print(f"[MODEL] 平台拥塞（第 {i + 1} 次），{backoff * (i + 1):.1f}s 后重试")
            await asyncio.sleep(backoff * (i + 1))


_failover_hook = None


def set_failover_hook(fn) -> None:
    """注册切换观测回调 fn(from_model, to_model, exc)；由上层写入 trace。"""
    global _failover_hook
    _failover_hook = fn


def _notify_failover(src: str, dst: str, exc: BaseException) -> None:
    if _failover_hook is None:
        return
    try:
        _failover_hook(src, dst, exc)
    except Exception:
        pass  # 观测失败绝不能影响故障切换本身


async def create_with_failover(client: Any, *, models: list[str], messages: Any,
                               kwargs: dict, attempt_timeout_s: float | None = None,
                               trace: dict | None = None) -> Any:
    """按模型链顺序尝试；前一个失败/超时才切下一个，链内全灭抛最后一次异常。

    每个候选各自带超时（attempt_timeout_s），所以「卡住不返回」也会在网关层
    被判定为失败并切换；调用方看到的仍是正常答复，不会收到弃权或异常提示。
    """
    chain = list(models) or primary_models()
    call_kwargs = dict(kwargs)
    if attempt_timeout_s is not None:
        call_kwargs.setdefault("timeout", attempt_timeout_s)
    last_exc: BaseException | None = None
    for i, name in enumerate(chain):
        try:
            return await _create_with_retry(
                client, model=name, messages=messages, kwargs=call_kwargs,
                retry_transient=False, trace=trace)
        except Exception as exc:
            last_exc = exc
            if i == len(chain) - 1:
                break
            nxt = chain[i + 1]
            print(f"[MODEL] {name} 不可用（{type(exc).__name__}: {str(exc)[:80]}），"
                  f"切换 {nxt}（{i + 2}/{len(chain)}）")
            _notify_failover(name, nxt, exc)
    raise last_exc  # type: ignore[misc]


class _Completions:
    def __init__(self, gateway: ModelClient) -> None:
        self._gateway = gateway

    async def create(self, *, model: str | list[str] | tuple[str, ...] | None = None,
                     messages: Any = None, **kwargs: Any) -> Any:
        # purpose 仅供观测（调用方可用关键字传入），不能透传给 OpenAI SDK。
        purpose = str(kwargs.pop("purpose", "") or kwargs.pop("_purpose", "")
                      or _CALL_PURPOSE.get() or "chat")
        started = time.monotonic()
        trace: dict = {"attempts": 0, "failed_models": []}
        chain: list[str] = []
        response = None
        error: BaseException | None = None
        try:
            client = self._gateway.primary
            if client is None:
                raise RuntimeError("模型不可用：未配置 LLM_API_KEY（硅基流动）")
            chain = chain_for(model or primary_model())
            if len(chain) == 1:
                response = await _create_with_retry(
                    client, model=chain[0], messages=messages, kwargs=kwargs,
                    trace=trace)
            else:
                response = await create_with_failover(
                    client, models=chain, messages=messages, kwargs=kwargs,
                    attempt_timeout_s=attempt_timeout(chain), trace=trace)
            return response
        except BaseException as exc:
            error = exc
            raise
        finally:
            _emit_model_called(purpose=purpose, chain=chain, trace=trace,
                               started=started, response=response, error=error)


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
