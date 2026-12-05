# -*- coding: utf-8 -*-
"""LangChain 改造开关：全部默认关闭，按链/按图灰度。"""
from __future__ import annotations

import os

from model_gateway import DEFAULT_PRIMARY_MODEL

_TRUE = {"1", "true", "yes", "on"}


def _flag(name: str, default: str = "0") -> bool:
    return str(os.getenv(name, default) or "").strip().lower() in _TRUE


def global_enabled() -> bool:
    return _flag("LANGCHAIN_ENABLED")


def _csv(name: str) -> set[str]:
    return {item.strip() for item in str(os.getenv(name, "") or "").split(",") if item.strip()}


def enabled_chains() -> set[str]:
    return _csv("LANGCHAIN_CHAINS")


def enabled_flows() -> set[str]:
    return _csv("LANGGRAPH_FLOWS")


def chain_enabled(name: str) -> bool:
    return global_enabled() and name in enabled_chains()


def flow_enabled(name: str) -> bool:
    return global_enabled() and name in enabled_flows()


def model_name() -> str:
    return str(os.getenv("LANGCHAIN_MODEL") or os.getenv("AGNES_MODEL") or DEFAULT_PRIMARY_MODEL)


def shadow_mode() -> bool:
    return _flag("LANGCHAIN_SHADOW")


def tracing_enabled() -> bool:
    return _flag("LANGCHAIN_TRACING")


def prompt_version() -> str:
    return str(os.getenv("LANGCHAIN_PROMPT_VERSION") or "v1")
