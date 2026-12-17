# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.intent.agent_intent。"""
import sys

from app.intent import agent_intent as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.intent.agent_intent")
sys.modules[__name__] = _impl
