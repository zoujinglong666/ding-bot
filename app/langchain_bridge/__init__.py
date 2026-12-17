# -*- coding: utf-8 -*-
"""LangChain / LangGraph 增量桥接层。默认关闭，不改变现有请求链路。"""
from app.langchain_bridge.chains import invoke_named
from app.langchain_bridge.config import chain_enabled, flow_enabled, global_enabled
from app.langchain_bridge.retrievers import ChatRagLiteRetriever, FunctionRetriever

__all__ = ["chain_enabled", "flow_enabled", "global_enabled", "invoke_named",
           "FunctionRetriever", "ChatRagLiteRetriever"]
