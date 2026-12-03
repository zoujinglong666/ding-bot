# -*- coding: utf-8 -*-
"""把现有检索函数包装为 LangChain Retriever，不引入向量库。"""
from __future__ import annotations

from typing import Any, Callable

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
