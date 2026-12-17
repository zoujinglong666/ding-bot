# -*- coding: utf-8 -*-
"""放音：用 Cassette 顶替模型网关 / 工具执行 / 发送 / 向量路由。

三条硬规则
----------
1. **不联网、不真发**：send 只记录调用，永远返回成功；
2. **录音里没有的调用不能静默通过**：写进 `unmatched`，由 runner/diff 升级为阻断项；
3. **同一请求优先匹配同一响应**（按 `_sha`），匹配不到才按顺序取，并记一条 drift。

发送不消费录音：Cassette 里的 send 是「录制当时发出去的」，回放产出的 send 是
「现在这段代码会发出去的」，两者都要留着给 runner 做一致性比对。
"""
from __future__ import annotations

import builtins
import functools

from app.agent_core.replay import seams as seams_mod
from app.agent_core.replay.cassette import Cassette
from app.agent_core.replay.wire import build_request, missing_response, rebuild_model

_CONSUMED_KINDS = ("model", "tool", "route")


def _recorded_error(text: str) -> BaseException:
    """把录音里的 `类型: 消息` 还原成同类异常。

    只还原内建异常类型（ConnectionError / TimeoutError / ValueError …）。还原不了
    就退回 RuntimeError，但消息保持原样——失败原因必须如实传递给上层话术。
    """
    raw = str(text or "")
    name, _, detail = raw.partition(":")
    cls = getattr(builtins, name.strip(), None)
    if isinstance(cls, type) and issubclass(cls, Exception):
        return cls(detail.strip() or name.strip())
    return RuntimeError(raw or "录制时失败")



class Player:
    """把边界替换成录音回放；`install()` / `close()` 成对使用。"""

    def __init__(self, cassette: Cassette, *, strict: bool = False):
        self.cassette = cassette
        self.strict = bool(strict)
        self._pool: dict[str, list] = {
            kind: [e for e in cassette.of(kind)] for kind in _CONSUMED_KINDS
        }
        self.sends: list[dict] = []
        self.model_calls: list[dict] = []
        self.tool_calls: list[dict] = []
        self.route_calls: list[dict] = []
        self.unmatched: list[dict] = []
        self.drift: list[dict] = []
        self._installed: list[tuple[object, str, object]] = []

    # ---------------------------------------------------------------- 生命周期
    def install(self) -> "Player":
        seams_mod.validate_registry()
        for seam in seams_mod.SEAMS:
            if seam.player_skips:
                continue
            owner = seam.owner()
            original = getattr(owner, seam.attr)
            if getattr(original, "_replay_player", False):
                continue
            wrapper = self._wrap(seam, original)
            setattr(owner, seam.attr, wrapper)
            self._installed.append((owner, seam.attr, original))
        return self

    def close(self) -> None:
        for owner, attr, original in reversed(self._installed):
            setattr(owner, attr, original)
        self._installed.clear()

    def __enter__(self) -> "Player":
        return self.install()

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ---------------------------------------------------------------- 匹配
    def _take(self, kind: str, request: dict):
        pool = self._pool.get(kind) or []
        sha = str(request.get("_sha") or "")
        if sha:
            for index, entry in enumerate(pool):
                if str(entry.request.get("_sha") or "") == sha:
                    return pool.pop(index)
        if not pool:
            return None
        entry = pool.pop(0)
        expected = str(entry.request.get("_sha") or "")
        if sha and expected and sha != expected and self.strict:
            self.drift.append({"kind": kind, "expected": expected, "actual": sha})
        return entry

    def _miss(self, kind: str, request: dict):
        self.unmatched.append({"kind": kind, "sha": request.get("_sha") or "",
                               "brief": _brief(kind, request)})
        return missing_response(kind)

    # ---------------------------------------------------------------- 包装
    def _wrap(self, seam: seams_mod.Seam, original):
        if seam.kind == "model":
            @functools.wraps(original)
            async def model_wrapper(*args, **kwargs):
                request = build_request("model", args, kwargs)
                entry = self._take("model", request)
                self.model_calls.append({"purpose": request.get("purpose") or "",
                                         "sha": request.get("_sha") or ""})
                if entry is None:
                    return self._miss("model", request)
                if entry.response.get("error"):
                    raise _recorded_error(entry.response["error"])
                return rebuild_model(entry.response)

            model_wrapper._replay_player = True
            return model_wrapper

        if seam.kind == "tool":
            @functools.wraps(original)
            async def tool_wrapper(*args, **kwargs):
                request = build_request("tool", args, kwargs)
                entry = self._take("tool", request)
                if entry is None:
                    self.tool_calls.append({"tool": request.get("tool") or "", "ok": False})
                    return self._miss("tool", request)
                self.tool_calls.append({
                    "tool": request.get("tool") or "",
                    "ok": bool((entry.response.get("structured") or {}).get("ok", True))
                    if isinstance(entry.response.get("structured"), dict) else True,
                })
                return (str(entry.response.get("text") or ""),
                        entry.response.get("structured"))

            tool_wrapper._replay_player = True
            return tool_wrapper

        if seam.kind == "send":
            @functools.wraps(original)
            async def send_wrapper(*args, **kwargs):
                request = build_request("send", args, kwargs)
                self.sends.append({"chat_id": request.get("chat_id") or "",
                                   "text": request.get("text") or ""})
                return True

            send_wrapper._replay_player = True
            return send_wrapper

        # route：同步
        @functools.wraps(original)
        def route_wrapper(*args, **kwargs):
            request = build_request("route", args, kwargs)
            entry = self._take("route", request)
            self.route_calls.append({"sha": request.get("_sha") or ""})
            if entry is None:
                return self._miss("route", request)
            return dict(entry.response or {})

        route_wrapper._replay_player = True
        return route_wrapper


def _brief(kind: str, request: dict) -> str:
    if kind == "model":
        return f"purpose={request.get('purpose') or '-'} messages={len(request.get('messages') or [])}"
    if kind == "tool":
        return f"tool={request.get('tool') or '-'}"
    if kind == "route":
        return f"question={str(request.get('question') or '')[:40]}"
    return ""
