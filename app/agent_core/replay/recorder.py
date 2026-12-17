# -*- coding: utf-8 -*-
"""录音：把不确定性边界（seams.SEAMS）的请求/响应写进 Cassette。

约束
----
- 只包边界函数，不碰业务控制流；卸载后必须还原成原来的函数对象；
- 记录失败**不能影响业务**：录音异常吞掉并打一行日志（与日志落库同一原则）；
- 模型失败也录（记 error），否则「模型挂了」这一轮无法重放，I3 就验不了。
"""
from __future__ import annotations

import functools
import os
import time
from pathlib import Path

from app.agent_core.replay import seams as seams_mod
from app.agent_core.replay.cassette import Cassette
from app.agent_core.replay.wire import build_request, build_response

_ACTIVE: list["Recorder"] = []


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class Recorder:
    """把边界调用录进 `Cassette`；可作上下文管理器。"""

    def __init__(self, cassette: Cassette, *, purpose: str = ""):
        self.cassette = cassette
        self.purpose = purpose
        self._installed: list[tuple[object, str, object]] = []

    def install(self) -> "Recorder":
        seams_mod.validate_registry()
        for seam in seams_mod.SEAMS:
            self._install_seam(seam)
        return self

    def _install_seam(self, seam: seams_mod.Seam) -> None:
        owner = seam.owner()
        original = getattr(owner, seam.attr)
        if getattr(original, "_replay_wrapped", False):
            return  # 已有一层录音，避免重复记录
        wrapper = self._wrap(seam, original)
        setattr(owner, seam.attr, wrapper)
        self._installed.append((owner, seam.attr, original))

    def _wrap(self, seam: seams_mod.Seam, original):
        cas, purpose = self.cassette, self.purpose

        def record(req: dict, resp: dict, started: float) -> None:
            try:
                cas.add(seam.kind, req, resp, latency_ms=_ms(started))
            except Exception as exc:  # noqa: BLE001 录音失败不能影响业务
                print(f"[REPLAY] 录音失败({seam.kind}): {type(exc).__name__}: {exc}")

        if seam.is_async:
            @functools.wraps(original)
            async def async_wrapper(*args, **kwargs):
                started = time.monotonic()
                req = build_request(seam.kind, args, kwargs, purpose)
                try:
                    result = await original(*args, **kwargs)
                except Exception as exc:
                    record(req, {"error": f"{type(exc).__name__}: {exc}"}, started)
                    raise
                record(req, build_response(seam.kind, result), started)
                return result

            async_wrapper._replay_wrapped = True
            return async_wrapper

        @functools.wraps(original)
        def sync_wrapper(*args, **kwargs):
            started = time.monotonic()
            req = build_request(seam.kind, args, kwargs, purpose)
            try:
                result = original(*args, **kwargs)
            except Exception as exc:
                record(req, {"error": f"{type(exc).__name__}: {exc}"}, started)
                raise
            record(req, build_response(seam.kind, result), started)
            return result

        sync_wrapper._replay_wrapped = True
        return sync_wrapper

    def close(self) -> None:
        for owner, attr, original in reversed(self._installed):
            setattr(owner, attr, original)
        self._installed.clear()

    def __enter__(self) -> "Recorder":
        return self.install()

    def __exit__(self, *exc_info) -> None:
        self.close()


def install_file_recorder(path: str | Path, *, purpose: str = "") -> Recorder:
    """进程级录音：环境变量 `REPLAY_RECORD` 指向文件时由入口调用一次。

    追加落盘（每条即时写），录音进程崩溃不会丢掉已经录到的回合。
    """
    target = Path(path)
    cassette = Cassette.load(target) if target.exists() else Cassette()
    cassette.attach_sink(target)
    recorder = Recorder(cassette, purpose=purpose).install()
    _ACTIVE.append(recorder)
    print(f"[REPLAY] 已开始录音 -> {target}（已有 {len(cassette)} 条）")
    return recorder


def stop_all() -> None:
    while _ACTIVE:
        _ACTIVE.pop().close()


def recording_path_from_env() -> str:
    return str(os.getenv("REPLAY_RECORD", "") or "").strip()
