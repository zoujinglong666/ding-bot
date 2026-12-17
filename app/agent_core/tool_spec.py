# -*- coding: utf-8 -*-
"""工具契约：从函数表升级为带 schema/副作用/权限/延迟加载的可治理资产。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolSpec:
    name: str
    desc: str = ""
    params: dict = field(default_factory=dict)
    side_effects: str = "read"
    idempotent: bool = True
    required_permissions: tuple[str, ...] = ()
    input_examples: tuple[str, ...] = ()
    defer_loading: bool = False
    cost_hint: float = 0.0
    # 需要用户本人确认：模型调用时先挂起（app.agent_core.pending_action），
    # 由用户在下一轮回「确认」才真正执行。声明在契约里，执行器只读这一处。
    requires_confirmation: bool = False


def spec_from_registry(name: str, registry: dict) -> ToolSpec:
    raw = dict((registry or {}).get(name) or {})
    return ToolSpec(
        name=name,
        desc=str(raw.get("desc") or ""),
        params=dict(raw.get("params") or {}),
        side_effects=str(raw.get("side_effects") or "read"),
        idempotent=bool(raw.get("idempotent", True)),
        required_permissions=tuple(raw.get("required_permissions") or ()),
        input_examples=tuple(raw.get("input_examples") or ()),
        defer_loading=bool(raw.get("defer_loading", False)),
        cost_hint=float(raw.get("cost_hint") or 0.0),
        requires_confirmation=bool(raw.get("requires_confirmation", False)),
    )


def catalog(registry: dict, include_deferred: bool = False) -> list[dict]:
    out = []
    for name in sorted(registry or {}):
        spec = spec_from_registry(name, registry)
        if spec.defer_loading and not include_deferred:
            continue
        out.append({
            "name": spec.name,
            "desc": spec.desc,
            "side_effects": spec.side_effects,
            "idempotent": spec.idempotent,
            "permissions": list(spec.required_permissions),
        })
    return out
