# -*- coding: utf-8 -*-
"""手动验证 OpenRouter 备用模型：连通性、reasoning 多轮延续、网关 429 故障转移。

用法：
    python -X utf8 evals/verify_openrouter.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv(override=True)

KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
MODEL = os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
BASE = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")


class _RateLimited:
    """模拟主模型 429，用于验证网关故障转移。"""

    class chat:
        class completions:
            @staticmethod
            async def create(**kwargs):
                raise RuntimeError("HTTP 429 rate limit exceeded")


async def main() -> int:
    if not KEY or KEY.startswith("<"):
        print("[FAIL] OPENROUTER_API_KEY 未配置")
        return 1

    from openai import AsyncOpenAI
    import model_gateway as gw

    client = AsyncOpenAI(api_key=KEY, base_url=BASE, timeout=180.0)
    print(f"[INFO] 模型: {MODEL}")

    print("[STEP1] 首轮请求（带 reasoning）...")
    question = "How many r's are in the word 'strawberry'?"
    try:
        resp1 = await client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": question}],
            extra_body={"reasoning": {"enabled": True}},
        )
    except Exception as e:
        print(f"[FAIL] 首轮请求失败: {type(e).__name__}: {e}")
        return 1
    msg1 = gw.assistant_message(resp1)
    print(f"[STEP1] 回答: {msg1.get('content')}")
    details = msg1.get("reasoning_details")
    print(f"[STEP1] reasoning_details: {'有 (' + str(len(details)) + ' 段)' if details else '无'}")

    print("[STEP2] 次轮请求（回传 reasoning_details）...")
    messages = [
        {"role": "user", "content": question},
        msg1,
        {"role": "user", "content": "Are you sure? Think carefully."},
    ]
    try:
        resp2 = await client.chat.completions.create(
            model=MODEL, messages=messages,
            extra_body={"reasoning": {"enabled": True}},
        )
    except Exception as e:
        print(f"[FAIL] 次轮请求失败: {type(e).__name__}: {e}")
        return 1
    msg2 = gw.assistant_message(resp2)
    print(f"[STEP2] 回答: {msg2.get('content')}")

    print("[STEP3] 网关故障转移（模拟主模型 429）...")
    gw.reset_cooldown()
    gateway = gw.DualModelClient(primary=_RateLimited(), backup=client)
    try:
        resp3 = await gateway.chat.completions.create(
            model="agnes-3.0-flash",
            messages=[{"role": "user", "content": "用一句话证明你收到了这条消息"}],
        )
    except Exception as e:
        print(f"[FAIL] 故障转移失败: {type(e).__name__}: {e}")
        return 1
    print(f"[STEP3] 切换后备模型回答: {resp3.choices[0].message.content}")

    print("[OK] 三项验证全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
