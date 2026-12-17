# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.flows.v2_task_state。"""
import sys

from app.flows import v2_task_state as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.flows.v2_task_state")
sys.modules[__name__] = _impl
