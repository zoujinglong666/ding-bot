# -*- coding: utf-8 -*-
"""进程内事件总线：先发事件不改投递，后续再逐步替换直连调用。"""
from __future__ import annotations

from collections import defaultdict
from threading import RLock, local
from collections.abc import Callable

from .journal import emit

Handler = Callable[[str, dict], None]
# handler 里再 publish 同一 topic 会形成环；超过该深度直接拒绝，避免无限递归
MAX_PUBLISH_DEPTH = 16


class EventBus:
    def __init__(self):
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._lock = RLock()
        self._local = local()

    def subscribe(self, topic: str, handler: Handler) -> Handler:
        """同一 handler 不重复注册，避免 reload 后重复执行。"""
        with self._lock:
            handlers = self._handlers[topic]
            if handler not in handlers:
                handlers.append(handler)
        return handler

    def publish(self, topic: str, payload: dict | None = None) -> dict:
        depth = getattr(self._local, "depth", 0)
        if depth >= MAX_PUBLISH_DEPTH:
            print(f"[EVENT-BUS] 跳过疑似回环的 publish（depth>={MAX_PUBLISH_DEPTH}）: {topic}")
            return {}
        self._local.depth = depth + 1
        try:
            payload = dict(payload or {})
            record = emit(f"bus.{topic}", topic=topic, payload=payload)
            with self._lock:
                handlers = list(self._handlers.get(topic, ()))
            for handler in handlers:
                try:
                    handler(topic, payload)
                except Exception as e:
                    print(f"[EVENT-BUS] handler 失败 {topic}: {e}")
            return record
        finally:
            self._local.depth = depth


BUS = EventBus()
