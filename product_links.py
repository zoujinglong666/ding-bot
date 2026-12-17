# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.tools.product_links。"""
import sys

from app.tools import product_links as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.tools.product_links")
sys.modules[__name__] = _impl
