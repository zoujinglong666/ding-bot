# -*- coding: utf-8 -*-
"""回放器：把一轮对话变成「可重放、可差分」的数据，为重构提供等价性证明。

四个部分（各自只做一件事）：
- `cassette`  录音文件（JSONL）与读写
- `seams`     不确定性边界的唯一登记表（模型/工具/发送/路由/入口）
- `recorder` / `player`  录与放（只包边界，不改控制流）
- `runner` / `diff` / `audit`  用同一个 `handle_event` 重放，再比对/审计

用法见 `docs/REPLAY.md`。

`audit` 是**惰性导出**：它在导入时会构造 `pending_action` 的 StateDict（进而解析
`state_path`）。若包初始化就 eager import，任何 `from app.agent_core.replay import ...`
都会把状态路径钉在导入那一刻——CLI 随后再设 `AGENT_STATE_DIR` 已来不及，
回放就会读写生产库里的挂起项。
"""
from __future__ import annotations

from app.agent_core.replay.cassette import Cassette, Entry
from app.agent_core.replay.diff import diff_outcomes, has_blocking
from app.agent_core.replay.findings import Finding
from app.agent_core.replay.player import Player
from app.agent_core.replay.recorder import Recorder, install_file_recorder, stop_all
from app.agent_core.replay.runner import Outcome, replay_all, replay_turn

_LAZY = {
    "audit_trace": "app.agent_core.replay.audit",
    "audit_rows": "app.agent_core.replay.audit",
    "audit_db": "app.agent_core.replay.audit",
    "is_confirm_ask": "app.agent_core.replay.audit",
}

__all__ = [
    "Cassette", "Entry", "Recorder", "Player", "Outcome",
    "replay_turn", "replay_all", "diff_outcomes", "has_blocking",
    "audit_trace", "audit_rows", "audit_db", "is_confirm_ask", "Finding",
    "install_file_recorder", "stop_all",
]


def __getattr__(name: str):
    module_name = _LAZY.get(name)
    if not module_name:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(module_name), name)
