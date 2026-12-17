# -*- coding: utf-8 -*-
"""统一模型适配：所有 LangChain 链共用 ChatOpenAI 实例与超时参数。"""
from __future__ import annotations

import os
from typing import Any

from app.langchain_bridge.config import model_name

_model_cache: dict[tuple, Any] = {}


def get_chat_model(*, temperature: float = 0.0, max_tokens: int = 500,
                   timeout: float = 30.0, top_p: float | None = None,
                   model: str | None = None):
    """惰性创建模型；参数与现有 AsyncOpenAI 调用保持一致。"""
    from langchain_openai import ChatOpenAI

    # 模型链由 model_gateway 的 OpenAI SDK 路径负责切换；LangChain 链只认单个模型名。
    if isinstance(model, (list, tuple)):
        model = model[0] if model else None
    name = model or model_name()
    key = (name, temperature, max_tokens, timeout, top_p)
    if key not in _model_cache:
        kwargs = {
            "model": name,
            "api_key": os.getenv("AGNES_API_KEY"),
            "base_url": os.getenv("AGNES_BASE_URL"),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "timeout": timeout,
            "max_retries": 0,
        }
        if top_p is not None:
            kwargs["model_kwargs"] = {"top_p": top_p}
        _model_cache[key] = ChatOpenAI(**kwargs)
    return _model_cache[key]


def _to_lc_messages(messages: list[dict] | None, system: str, user: str):
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    rows = messages or [
        {"role": "system", "content": system or ""},
        {"role": "user", "content": user or ""},
    ]
    out = []
    for row in rows:
        role = str(row.get("role") or "user")
        raw = row.get("content")
        # 多模态 content 是 block 列表（vision），必须原样透传，不能 str() 字符串化。
        content = raw if isinstance(raw, list) else str(raw or "")
        if role == "system":
            out.append(SystemMessage(content=content))
        elif role == "assistant":
            out.append(AIMessage(content=content))
        else:
            out.append(HumanMessage(content=content))
    return out


async def invoke_text(*, system: str = "", user: str = "",
                      messages: list[dict] | None = None,
                      temperature: float = 0.0, max_tokens: int = 500,
                      timeout: float = 30.0, top_p: float | None = None,
                      model: str | None = None,
                      callbacks: list[Any] | None = None) -> str:
    """prompt | ChatOpenAI | StrOutputParser，返回与 OpenAI SDK 一致的纯文本。"""
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate

    prompt = ChatPromptTemplate.from_messages([("placeholder", "{messages}")])
    chain = prompt | get_chat_model(
        temperature=temperature, max_tokens=max_tokens,
        timeout=timeout, top_p=top_p, model=model) | StrOutputParser()
    config = {"callbacks": callbacks} if callbacks else None
    result = await chain.ainvoke(
        {"messages": _to_lc_messages(messages, system, user)}, config=config)
    return str(result or "")
