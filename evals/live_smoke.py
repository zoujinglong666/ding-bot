# -*- coding: utf-8 -*-
"""真实模型冒烟测试：对 GLM-4.7-Flash 发真实请求，不 mock。

为什么单独有它：单元测试全部是打桩的，只能证明"代码分支没崩"，证明不了
"模型真的可用、真的按格式答、延迟能接受"。这里用真实 API 验四件事：
1. 鉴权与模型 ID 有效（不是 401/404）
2. 中文产出正常（不是空串/乱码）
3. 原生 function calling 可用（工具调用依赖它）
4. JSON 结构化输出可解析
5. 延迟可接受（拿 p50 说话，不猜）

用法：python -X utf8 evals/live_smoke.py
退出码：0 全通过；1 有失败（可直接进 CI 的 smoke 阶段）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         ".env"), override=True)

from app.integrations import model_gateway  # noqa: E402


def _client() -> model_gateway.ModelClient:
    """用真实网关（而非裸 SDK），这样思考开关/拥塞重试也会被一起验证。"""
    if not model_gateway.api_key():
        raise SystemExit("未配置 LLM_API_KEY，无法做真实模型测试")
    return model_gateway.ModelClient()


async def check_basic(client: AsyncOpenAI) -> tuple[bool, str]:
    t0 = time.monotonic()
    resp = await client.chat.completions.create(
        model=model_gateway.primary_model(),
        messages=[{"role": "user", "content": "用一句话说明什么是向量数据库。"}],
        max_tokens=200, temperature=0.2)
    cost = (time.monotonic() - t0) * 1000
    text = (resp.choices[0].message.content or "").strip()
    ok = len(text) >= 8 and any("\u4e00" <= ch <= "\u9fff" for ch in text)
    return ok, f"latency={cost:.0f}ms chars={len(text)} sample={text[:40]}"


async def check_tool_calling(client: AsyncOpenAI) -> tuple[bool, str]:
    tools = [{
        "type": "function",
        "function": {
            "name": "get_group_stats",
            "description": "查询钉钉群发言统计",
            "parameters": {
                "type": "object",
                "properties": {"days": {"type": "integer", "description": "统计天数"}},
                "required": ["days"],
            },
        },
    }]
    resp = await client.chat.completions.create(
        model=model_gateway.primary_model(),
        messages=[{"role": "user", "content": "帮我统计一下群里最近 3 天的发言情况"}],
        tools=tools, max_tokens=200, temperature=0.2)
    calls = resp.choices[0].message.tool_calls or []
    if not calls:
        return False, "未返回 tool_calls"
    name = calls[0].function.name
    try:
        args = json.loads(calls[0].function.arguments or "{}")
    except json.JSONDecodeError:
        return False, f"arguments 不是合法 JSON: {calls[0].function.arguments!r}"
    ok = name == "get_group_stats" and args.get("days") == 3
    return ok, f"name={name} args={args}"


async def check_json(client: AsyncOpenAI) -> tuple[bool, str]:
    resp = await client.chat.completions.create(
        model=model_gateway.primary_model(),
        messages=[{"role": "user",
                   "content": '只输出 JSON：{"intent": "<意图>", "confidence": <0~1>}，'
                              '针对这句话判断意图：今天谁发言最多'}],
        max_tokens=200, temperature=0.2)
    text = (resp.choices[0].message.content or "").strip()
    text = text.replace("```json", "").replace("```", "").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return False, f"不是合法 JSON: {text[:60]!r}"
    return (bool(data.get("intent")), f"parsed={data}")


async def measure_latency(client: AsyncOpenAI, rounds: int = 3) -> tuple[bool, str]:
    samples = []
    for _ in range(rounds):
        t0 = time.monotonic()
        await client.chat.completions.create(
            model=model_gateway.primary_model(),
            messages=[{"role": "user", "content": "回答两个字：收到"}],
            max_tokens=16, temperature=0.0)
        samples.append((time.monotonic() - t0) * 1000)
    samples.sort()
    p50 = samples[len(samples) // 2]
    return p50 < 8000, f"p50={p50:.0f}ms samples={[round(s) for s in samples]}"


async def main() -> int:
    client = _client()
    print(f"[SMOKE] model={model_gateway.primary_model()} base={model_gateway.primary_base()}")
    checks = [
        ("basic_chat", check_basic),
        ("function_calling", check_tool_calling),
        ("json_output", check_json),
        ("latency", measure_latency),
    ]
    failed = []
    for name, fn in checks:
        try:
            ok, detail = await fn(client)
        except Exception as e:      # 网络/鉴权/限流都要如实暴露，不吞
            ok, detail = False, f"{type(e).__name__}: {str(e)[:160]}"
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        if not ok:
            failed.append(name)
    print(f"[SMOKE] 结果：{len(checks) - len(failed)}/{len(checks)} 通过"
          + (f"，失败={failed}" if failed else ""))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
