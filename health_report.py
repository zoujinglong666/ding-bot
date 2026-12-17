# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.runtime.health_report。"""
import sys

from app.runtime import health_report as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
