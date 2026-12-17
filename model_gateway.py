# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.integrations.model_gateway。"""
import sys

from app.integrations import model_gateway as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.integrations.model_gateway")
sys.modules[__name__] = _impl
