# -*- coding: utf-8 -*-
"""把 print 同步写入 SQLite 日志，安装幂等。

2026-12-04 日志确认的问题：reply_bot 被 reload / 被 bot.py 二次 import 时，
模块级 `builtins.print = _sqlite_print` 会重复执行，第二次的 _ORIGINAL_PRINT
指向上一次的包装函数，形成链式调用——每条日志写两遍，reload 甚至无限递归。
这里把"是否已安装"的状态放在模块级，重复调用只返回已有包装函数。
"""
from __future__ import annotations

import builtins
from typing import Any
from collections.abc import Callable


_MARK = "_agent_sqlite_print"
_ORIGINAL_MARK = "_agent_original_print"


def install_sqlite_stdout(log_store: Any, enabled: bool = True) -> Callable[..., None]:
    """安装 print → SQLite 包装；重复调用返回同一个包装函数，不重复落库。"""
    current = getattr(builtins, "print")
    if getattr(current, _MARK, False):
        return current

    original = current

    def _sqlite_print(*args, **kwargs) -> None:
        try:
            sep = kwargs.get("sep", " ")
            log_store.append_console(sep.join(str(arg) for arg in args))
        except Exception:
            pass
        original(*args, **kwargs)

    setattr(_sqlite_print, _MARK, True)
    setattr(_sqlite_print, _ORIGINAL_MARK, original)
    if enabled:
        builtins.print = _sqlite_print
    return _sqlite_print
