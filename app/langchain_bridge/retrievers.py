# -*- coding: utf-8 -*-
"""把现有检索函数包装为 LangChain Retriever，不引入向量库。"""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import Field


class FunctionRetriever(BaseRetriever):
    """内部仍调用现有 DWS / HTTP / 2-gram 检索函数。"""

    name: str = "function_retriever"
    func: Any = Field(default=None)
    loader: Callable[..., Any] | None = Field(default=None)

    model_config = {"arbitrary_types_allowed": True}

    async def _get_relevant_documents(self, query: str, **kwargs) -> list[Document]:
        if self.func is None:
            return []
        result = self.func(query) if self.loader is None else self.loader(query, self.func)
        if hasattr(result, "__await__"):
            result = await result
        return [Document(page_content=str(result or ""), metadata={"retriever": self.name})]


class ChatRagLiteRetriever(FunctionRetriever):
    """群消息 RAG-lite：复用 search_chat 的实时拉取 + 关键词/2-gram + LLM 重排。

    只检索当前群、仅内存排序、不落库；每条消息为一个 Document，
    metadata 带 ts / sender / score，便于下游统一消费。
    """

    name: str = "chat_rag_lite"
    chat_id: str = ""
    days: int = Field(default=7, ge=1, le=30)
    limit: int = Field(default=30, ge=1, le=60)
    keyword: str = ""

    async def _get_relevant_documents(self, query: str, **kwargs) -> list[Document]:
        if not self.chat_id:
            return []
        from app.tools.chat_tools import rag_lite_retrieve

        ranked, failed = await rag_lite_retrieve(
            query=query, chat_id=self.chat_id, days=self.days, limit=self.limit,
            keyword=self.keyword or query)
        if failed:
            return []
        return [
            Document(
                page_content=f"[{m.ts}] {m.sender}: {m.text}",
                metadata={"retriever": self.name, "ts": m.ts, "sender": m.sender,
                          "score": m.score, "message_id": m.mid},
            )
            for m in ranked
        ]
