# -*- coding: utf-8 -*-
"""单实例归属：同一状态目录只允许一个 reply_bot 进程监听事件流。

2026-12-23 事故：用户通过 start.bat 又启动了一个实例，与已在运行的实例
同时订阅钉钉事件流；进程内去重（mark_seen / mark_content_seen /
mark_message_seen）跨不了进程，同一条消息产生两个 turn、两条回复。
I1 单出口的前提是「只有一个进程在消费入站事件」，因此用 OS 级独占文件锁
在启动阶段唯一裁决，进程退出（含强杀）由系统自动释放锁。
"""
from __future__ import annotations

from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None


def acquire_instance_lock(path: Path | str):
    """获取独占文件锁；成功返回文件句柄（调用方需全程持有），失败返回 None。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "a+b")
    try:
        f.seek(0)
        if f.read(1) == b"":
            f.write(b"\0")
            f.flush()
        f.seek(0)
        if msvcrt is not None:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        elif fcntl is not None:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None
