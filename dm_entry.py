# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.runtime.dm_entry。"""
import sys

from app.runtime import dm_entry as _impl

if __name__ == "__main__":
    raise SystemExit("请通过 app 包导入 app.runtime.dm_entry")
sys.modules[__name__] = _impl
