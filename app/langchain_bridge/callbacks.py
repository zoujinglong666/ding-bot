# -*- coding: utf-8 -*-
"""把 LangChain 链事件映射回现有 request_trace 体系，不启用 LangSmith。"""
from __future__ import annotations

from collections.abc import Callable

from langchain_core.callbacks import BaseCallbackHandler
import contextlib


class TraceCallbackHandler(BaseCallbackHandler):
    def __init__(self, trace_fn: Callable[[str, object], None] | None = None):
        self.trace_fn = trace_fn

    def _add(self, key: str, value: object) -> None:
        if self.trace_fn:
            with contextlib.suppress(Exception):
                self.trace_fn(key, value)

    def on_chain_start(self, serialized: dict, inputs: dict, **kwargs) -> None:
        self._add("lc_chain_start", (serialized or {}).get("name") or "chain")

    def on_chain_end(self, outputs: dict, **kwargs) -> None:
        self._add("lc_chain_end", True)

    def on_chain_error(self, error: BaseException, **kwargs) -> None:
        self._add("lc_chain_error", f"{type(error).__name__}: {error}")

    def on_llm_start(self, serialized: dict, prompts: list[str], **kwargs) -> None:
        self._add("lc_llm_calls", 1)

    def on_llm_end(self, response, **kwargs) -> None:
        try:
            usage = response.llm_output.get("token_usage") or {}
            self._add("lc_tokens", {
                "prompt": usage.get("prompt_tokens"),
                "completion": usage.get("completion_tokens"),
            })
        except Exception:
            pass
