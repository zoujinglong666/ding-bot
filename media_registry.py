# -*- coding: utf-8 -*-
"""入站图片的临时登记：让「用户刚发的图」能被后续写操作复用。

原来 describe_inbound_image 解析完就删掉临时文件，模型只拿到一段文字描述，
于是请假审批里的「图片」控件（病假条、就诊证明）永远填不上。
这里按 (群, 发送人) 记住最近一张图的本地路径，15 分钟过期；
换图或过期时清理旧文件，避免临时目录无限增长。
"""
from __future__ import annotations

import os
import time

MAX_AGE = 900          # 15 分钟：比一次对话长，比一次会话短

_IMAGES: dict[str, tuple[str, float]] = {}


def _key(chat_id: str, sender_id: str = "", sender: str = "") -> str:
    return f"{chat_id or ''}|{str(sender_id or sender or '').strip()}"


def _remove(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
        # 这些文件都放在 _inimg_keep_ 临时目录里，顺手把空目录清掉
        parent = os.path.dirname(path or "")
        if parent and os.path.basename(parent).startswith("_inimg_keep_"):
            try:
                os.rmdir(parent)
            except OSError:
                pass
    except OSError:
        pass


def _sweep(now: float | None = None) -> None:
    now = now or time.time()
    for key, (path, ts) in list(_IMAGES.items()):
        if now - ts > MAX_AGE:
            _IMAGES.pop(key, None)
            _remove(path)


def register(chat_id: str, path: str, sender_id: str = "", sender: str = "") -> None:
    """登记刚收到的图片路径；同一用户只保留最近一张。"""
    if not path or not os.path.exists(path):
        return
    _sweep()
    key = _key(chat_id, sender_id, sender)
    old = _IMAGES.get(key)
    # 同一路径（重复登记）不删，避免把正在用的文件清掉
    if old and old[0] != path:
        _remove(old[0])
    _IMAGES[key] = (path, time.time())


def recent_path(chat_id: str, sender_id: str = "", sender: str = "") -> str:
    """取该用户最近一张图的本地路径；过期/不存在返回空串（不消费）。"""
    _sweep()
    item = _IMAGES.get(_key(chat_id, sender_id, sender))
    if not item:
        return ""
    path, ts = item
    if time.time() - ts > MAX_AGE or not os.path.exists(path):
        _IMAGES.pop(_key(chat_id, sender_id, sender), None)
        return ""
    return path


def take(chat_id: str, sender_id: str = "", sender: str = "") -> list[str]:
    """取走最近一张图（提交成功后清理，避免下一单误用旧图）。"""
    path = recent_path(chat_id, sender_id, sender)
    if not path:
        return []
    _IMAGES.pop(_key(chat_id, sender_id, sender), None)
    return [path]


def clear() -> None:
    """仅供测试：清空登记并删除文件。"""
    for path, _ in _IMAGES.values():
        _remove(path)
    _IMAGES.clear()
