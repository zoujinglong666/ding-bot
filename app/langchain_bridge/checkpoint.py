# -*- coding: utf-8 -*-
"""LangGraph checkpointer 工厂。

图状态只做运行时游标；业务状态仍由 TaskStore / Outbox 持久化，不引入新数据库。
"""
from __future__ import annotations


def build_checkpointer():
    from langgraph.checkpoint.memory import InMemorySaver

    return InMemorySaver()
