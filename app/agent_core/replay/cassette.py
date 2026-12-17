# -*- coding: utf-8 -*-
"""Cassette：一轮或多轮对话的「不确定性边界」录音（JSONL，一行一条）。

录什么
------
只录**无法确定性重算**的东西：
  turn  —— 回合入口（事件 + 问题），回放从这里开始
  model —— 模型网关的请求/响应（含工具调用、错误）
  tool  —— 工具执行的请求/结构化结果
  send  —— 真正发出去的消息
  route —— 向量路由结果（依赖 embedding，换机器会变）

不录确定性函数（意图契约、覆盖判定、文案拼接）——它们的等价性正是回放要证明的东西。

为什么是 JSONL
--------------
一条一行、可追加、可 diff、可直接进 git；录音进程崩溃也只丢最后一行，
不会像整份 JSON 那样全部损坏。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

SCHEMA_VERSION = 1
KINDS = ("turn", "model", "tool", "send", "route")


def stable_sha(value: object) -> str:
    """请求指纹：用于「同一请求回放同一响应」的匹配，不参与业务判断。"""
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def jsonable(value: object) -> object:
    """把任意对象收敛成可 JSON 往返的形状（Path/时间等一律 str）。"""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


@dataclass
class Entry:
    kind: str
    seq: int
    request: dict = field(default_factory=dict)
    response: dict = field(default_factory=dict)
    latency_ms: int = 0

    def as_dict(self) -> dict:
        return {"v": SCHEMA_VERSION, "kind": self.kind, "seq": self.seq,
                "request": self.request, "response": self.response,
                "latency_ms": self.latency_ms}

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False, default=str)

    @classmethod
    def from_dict(cls, data: dict) -> "Entry":
        return cls(kind=str(data.get("kind") or ""),
                   seq=int(data.get("seq") or 0),
                   request=dict(data.get("request") or {}),
                   response=dict(data.get("response") or {}),
                   latency_ms=int(data.get("latency_ms") or 0))


class Cassette:
    """录音集合。`sink` 非空时每条即时追加落盘（录音进程崩溃不丢已录内容）。"""

    def __init__(self, meta: dict | None = None, entries: Iterable[Entry] | None = None,
                 sink: str | Path | None = None):
        self.meta = dict(meta or {})
        self.entries: list[Entry] = list(entries or [])
        self._sink = Path(sink) if sink else None
        if self._sink is not None:
            self._sink.parent.mkdir(parents=True, exist_ok=True)
            if not self._sink.exists():
                self._append_line({"v": SCHEMA_VERSION, "kind": "_meta", "meta": self.meta})

    def attach_sink(self, path: str | Path) -> Path:
        """把已有录音接到一个追加落盘的文件上（进程内录制真实流量用）。"""
        self._sink = Path(path)
        self._sink.parent.mkdir(parents=True, exist_ok=True)
        if not self._sink.exists():
            self._append_line({"v": SCHEMA_VERSION, "kind": "_meta", "meta": self.meta})
        return self._sink

    # ---------------------------------------------------------------- 写入
    def add(self, kind: str, request: dict, response: dict,
            latency_ms: int = 0) -> Entry:
        entry = Entry(kind=str(kind), seq=len(self.entries),
                      request=dict(request or {}), response=dict(response or {}),
                      latency_ms=int(latency_ms or 0))
        self.entries.append(entry)
        if self._sink is not None:
            self._append_line(entry.as_dict())
        return entry

    def _append_line(self, data: dict) -> None:
        assert self._sink is not None
        with self._sink.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps({"v": SCHEMA_VERSION, "kind": "_meta",
                                 "meta": self.meta}, ensure_ascii=False) + "\n")
            for entry in self.entries:
                fh.write(entry.to_json() + "\n")
        return target

    # ---------------------------------------------------------------- 读取
    @classmethod
    def load(cls, path: str | Path) -> "Cassette":
        source = Path(path)
        meta: dict = {}
        entries: list[Entry] = []
        with source.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 崩溃留下的半行：跳过，不让整份录音不可用
                if data.get("kind") == "_meta":
                    meta = dict(data.get("meta") or {})
                    continue
                entries.append(Entry.from_dict(data))
        return cls(meta=meta, entries=entries)

    # ---------------------------------------------------------------- 视图
    def of(self, kind: str) -> list[Entry]:
        return [e for e in self.entries if e.kind == kind]

    def turns(self) -> list[Entry]:
        return self.of("turn")

    def __len__(self) -> int:
        return len(self.entries)
