# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.flows.v2_build_flow。"""
import sys

from app.flows import v2_build_flow as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.flows.v2_build_flow")
sys.modules[__name__] = _impl
