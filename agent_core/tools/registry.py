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
            if rule.get("required"):
                # 工具按「主参数 or 别名」读取；required 也必须认别名，
                # 否则模型用登记的别名反而被判缺参（alias 本身已是契约的一部分）。
                candidates = [value] + [args.get(a) for a in (rule.get("aliases") or ())]
                if not any(v is not None and str(v).strip() for v in candidates):
                    return False, f"参数校验失败：缺少必填参数 {key}（{spec.get('desc', '')}）。请重新输出 [TOOL] 指令并带上 {key}", args
            if value is not None and rule.get("type") == "int":
                try:
                    args[key] = int(value)
                except (TypeError, ValueError):
                    return False, f"参数校验失败：{key} 必须是整数，收到「{value}」。请修正后重新输出 [TOOL] 指令", args
            elif value is not None and rule.get("type") == "str" and not isinstance(value, str):
                args[key] = str(value)
        # 未声明参数在唯一契约点剔除：工具实际读取的参数（含别名）都已在
        # params 声明，留下的只可能是模型幻觉。仍留痕，便于追查幻觉来源。
        unknown = sorted(k for k in args if k not in declared)
        if unknown:
            print(f"[TOOL] {name} 丢弃未声明参数（模型幻觉）: {unknown}")
            args = {k: v for k, v in args.items() if k in declared}
        return True, "", args
