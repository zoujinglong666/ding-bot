# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.integrations.dws_client。"""
import sys

from app.integrations import dws_client as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.integrations.dws_client")
sys.modules[__name__] = _impl
