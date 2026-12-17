# -*- coding: utf-8 -*-
"""部署/启动前检查：意图向量路由的 embedding 后端是否可用。

- 显式配置 local/api 却拿不到后端 → 退出码 1（配置与运行不一致，必须修）；
- auto/none 下降级到 n-gram → 打印告警但退出 0：这是允许的降级模式，
  只是改写集召回会显著下降、更多请求回落到 LLM。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.agent_core import embeddings  # noqa: E402


def main() -> int:
    name = embeddings.backend_name()
    available = embeddings.available()
    print(f"[EMBED] backend={name} available={available}")
    configured = (os.getenv("EMBEDDING_BACKEND", "auto") or "auto").strip().lower()
    if configured in ("local", "api") and not available:
        print("[EMBED] 未通过：显式配置了 embedding 后端但不可用，"
              "请安装 fastembed 或检查 API 配置")
        return 1
    if not available:
        print("[EMBED] 警告：向量路由退化为 n-gram，改写集召回会显著下降，"
              "意图识别将更多依赖 LLM（延迟与成本上升）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
