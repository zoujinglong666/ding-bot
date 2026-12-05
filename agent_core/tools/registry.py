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
        declared = dict(spec.get("params") or {})
        for key, rule in declared.items():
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
        # 未声明参数不做剔除（可能存在工具读取未登记参数的情况，剔除会静默破坏行为），
        # 但必须留痕：模型参数幻觉与 params 声明缺失都能从这条日志里看出来。
        unknown = sorted(k for k in args if k not in declared)
        if unknown:
            print(f"[TOOL] {name} 收到未在 params 中声明的参数: {unknown}")
        return True, "", args
