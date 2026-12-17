# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.memory.memory_store。"""
import sys

from app.memory import memory_store as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.memory.memory_store")
sys.modules[__name__] = _impl
