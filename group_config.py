# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.config.group_config。"""
import sys

from app.config import group_config as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.config.group_config")
sys.modules[__name__] = _impl
