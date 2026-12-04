# -*- coding: utf-8 -*-
"""工具层：注册表查询与参数契约校验。"""
from __future__ import annotations


class ToolRegistry:
    def __init__(self, registry: dict):
        self.registry = registry or {}

    def names(self) -> list[str]:
        return sorted(self.registry)

    def has(self, name: str) -> bool:
        return name in self.registry

    def get(self, name: str) -> dict | None:
        return self.registry.get(name)

    def validate_params(self, name: str, raw_args: object) -> tuple[bool, str, dict]:
        """返回 (ok, error_message, normalized_args)。"""
        spec = self.get(name) or {}
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        for key, rule in dict(spec.get("params") or {}).items():
            value = args.get(key)
            if rule.get("required") and (value is None or str(value).strip() == ""):
                return False, f"参数校验失败：缺少必填参数 {key}（{spec.get('desc', '')}）。请重新输出 [TOOL] 指令并带上 {key}", args
            if value is not None and rule.get("type") == "int":
                try:
                    args[key] = int(value)
                except (TypeError, ValueError):
                    return False, f"参数校验失败：{key} 必须是整数，收到「{value}」。请修正后重新输出 [TOOL] 指令", args
            elif value is not None and rule.get("type") == "str" and not isinstance(value, str):
                args[key] = str(value)
        return True, "", args
