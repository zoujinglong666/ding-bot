# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.runtime.pipeline_service。"""
import sys

from app.runtime import pipeline_service as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.runtime.pipeline_service")
sys.modules[__name__] = _impl
