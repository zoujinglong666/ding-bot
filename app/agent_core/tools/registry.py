# -*- coding: utf-8 -*-
"""工具/路由注册表：可枚举、可校验，处理器经 Registry 注册与注入。

三类注册表：
- `ToolRegistry`：工具契约（名称/参数/执行器/缓存/是否需要确认）；
- `WriteToolRegistry`：写操作工具集合，启动时校验每个写工具都显式声明
  `requires_confirmation`（True/False 都算声明，缺声明直接启动失败）；
- `IntentRouteRegistry`：确定性意图 → (tag, handler) 的唯一路由表。

`HandlerRegistry` 保存「模块名 + 函数名」符号引用并在调用时解析，注册表里
不再直接固化模块全局函数；处理器在定义处用装饰器自注册，测试替换模块函数
后注入占位符也会解析到当前绑定。
"""
from __future__ import annotations

import importlib
import json
import re
import sys
from collections.abc import Mapping
from typing import Any, Callable


class InjectedHandler:
    """注册表注入的处理器占位符：调用时才解析模块当前绑定。"""

    def __init__(self, registry: "HandlerRegistry", name: str):
        self.registry = registry
        self.name = name

    def __call__(self, *args, **kwargs):
        return self.registry.resolve(self.name)(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<Injected {self.registry.kind}:{self.name}>"


class HandlerRegistry:
    """处理器符号注册表：只记「模块 + 属性名」，解析时动态注入。"""

    def __init__(self, kind: str = "handler"):
        self.kind = kind
        self._refs: dict[str, tuple[str, str]] = {}

    def register(self, name: str):
        """装饰器：`@handlers.register("name")` 在函数定义处登记符号。"""
        def decorator(handler):
            if name in self._refs:
                raise ValueError(f"{self.kind} 处理器重复注册: {name}")
            if not callable(handler):
                raise TypeError(f"{self.kind} 处理器不可调用: {name}")
            self._refs[name] = (str(handler.__module__), str(handler.__name__))
            return handler
        return decorator

    def register_callable(self, name: str, handler: Callable) -> None:
        if name in self._refs:
            raise ValueError(f"{self.kind} 处理器重复注册: {name}")
        if not callable(handler):
            raise TypeError(f"{self.kind} 处理器不可调用: {name}")
        self._refs[name] = (str(handler.__module__), str(handler.__name__))

    def has(self, name: str) -> bool:
        return name in self._refs

    def names(self) -> list[str]:
        return sorted(self._refs)

    def resolve(self, name: str):
        try:
            module_name, attr = self._refs[name]
        except KeyError as exc:
            raise KeyError(f"{self.kind} 处理器未注册: {name}") from exc
        module = sys.modules.get(module_name)
        if module is None:
            module = importlib.import_module(module_name)
        handler = getattr(module, attr)
        if not callable(handler):
            raise TypeError(f"{self.kind} 处理器不可调用: {name}")
        return handler

    def inject(self, name: str) -> InjectedHandler:
        if name not in self._refs:
            raise KeyError(f"{self.kind} 处理器未注册: {name}")
        return InjectedHandler(self, name)

    def validate(self) -> None:
        errors = []
        for name in self.names():
            try:
                self.resolve(name)
            except Exception as exc:  # noqa: BLE001 启动校验要汇总所有问题
                errors.append(f"{name}: {type(exc).__name__}: {exc}")
        if errors:
            raise ValueError(f"{self.kind} 处理器注册表校验失败：" + "；".join(errors))

    def __contains__(self, name: object) -> bool:
        return name in self._refs

    def __iter__(self):
        return iter(self.names())

    def __len__(self) -> int:
        return len(self._refs)


class ToolRegistry(Mapping):
    """工具契约注册表：兼容原有 dict 的枚举/索引/get/items 用法。"""

    def __init__(self, registry: dict | None = None):
        if isinstance(registry, ToolRegistry):
            self.registry: dict[str, dict] = dict(registry.registry)
        else:
            self.registry = dict(registry or {})

    def names(self) -> list[str]:
        return sorted(self.registry)

    def has(self, name: str) -> bool:
        return name in self.registry

    def get(self, name: str, default: Any = None) -> dict | None:
        return self.registry.get(name, default)

    def register(self, name: str, spec: dict) -> None:
        if name in self.registry:
            raise ValueError(f"工具重复注册: {name}")
        if not isinstance(spec, dict):
            raise TypeError(f"工具契约必须是 dict: {name}")
        self.registry[name] = dict(spec)

    def validate(self) -> None:
        """启动断言：每个工具都声明 requires_confirmation，且契约可执行。"""
        errors: list[str] = []
        for name in self.names():
            spec = self.registry.get(name)
            if not isinstance(spec, dict):
                errors.append(f"工具 {name} 契约不是 dict")
                continue
            if not callable(spec.get("run")):
                errors.append(f"工具 {name} 缺少可调用的 run")
            if not isinstance(spec.get("params") or {}, dict):
                errors.append(f"工具 {name} 的 params 不是 dict")
            if "requires_confirmation" not in spec:
                errors.append(f"工具 {name} 未声明 requires_confirmation")
            elif not isinstance(spec.get("requires_confirmation"), bool):
                errors.append(f"工具 {name} 的 requires_confirmation 必须是 bool")
        if errors:
            raise ValueError("工具注册表校验失败：" + "；".join(errors))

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
            elif value is not None and rule.get("type") == "list":
                # 批量查询参数（如 contacts.names）：模型可能给数组或
                # 逗号/顿号分隔字符串，这里统一成去重后的短字符串列表。
                if isinstance(value, (list, tuple)):
                    items = [str(x).strip() for x in value]
                else:
                    raw_list = str(value).strip()
                    if raw_list.startswith("["):
                        try:
                            parsed_list = json.loads(raw_list)
                        except Exception:
                            parsed_list = None
                        items = ([str(x).strip() for x in parsed_list]
                                 if isinstance(parsed_list, list) else [raw_list])
                    else:
                        items = [x.strip() for x in re.split(r"[,，、;；\n]+", raw_list)]
                args[key] = list(dict.fromkeys(x for x in items if x))
        # 未声明参数在唯一契约点剔除：工具实际读取的参数（含别名）都已在
        # params 声明，留下的只可能是模型幻觉。仍留痕，便于追查幻觉来源。
        unknown = sorted(k for k in args if k not in declared)
        if unknown:
            print(f"[TOOL] {name} 丢弃未声明参数（模型幻觉）: {unknown}")
            args = {k: v for k, v in args.items() if k in declared}
        # 契约级业务校验（如 contacts scope=search 必须带过滤条件）：
        # 与 handler 内部兜底同源但更早执行，plan 校验/执行器/模型修复都读这一份，
        # 避免非法调用进入 handler 后才报错并记成工具失败。
        hook = spec.get("validate")
        if callable(hook):
            try:
                error = str(hook(args) or "")
            except Exception as exc:  # noqa: BLE001 契约校验失败按不可执行处理
                error = f"参数校验失败：{type(exc).__name__}: {exc}"
            if error:
                return False, error, args
        return True, "", args

    def fill_slot_params(self, name: str, raw_args: object,
                        decision: dict | None) -> dict:
        """按契约声明的槽位绑定，把意图槽位补进工具参数。

        契约里 `params.<name>.slot` 声明「这个参数的值来自哪个意图槽位」；
        调用方（计划/ReAct）没给这个参数时，用槽位值补上。

        为什么需要（2026-12-23 线上缺陷）：用户问「我最近有什么日程」，模型把时间
        措辞写进参数 `time=最近`，但契约没声明 `time` → 在契约校验点被当幻觉丢掉 →
        工具按默认口径只查今天 → 用户要的区间被静默窄化（漏答，违反 I2）。
        契约是参数的唯一声明处，槽位绑定也写在这里，执行层只按声明装配。

        只补「调用方没给」的参数，不覆盖模型显式给出的值；槽位缺失时不做任何事。
        """
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        spec = self.get(name) or {}
        slots = (decision or {}).get("slots") if isinstance(decision, dict) else None
        if not isinstance(slots, dict) or not slots:
            return args
        for pname, rule in (spec.get("params") or {}).items():
            if not isinstance(rule, dict):
                continue
            slot = str(rule.get("slot") or "").strip()
            if not slot:
                continue
            if args.get(pname) not in (None, ""):
                continue
            value = slots.get(slot)
            if value in (None, ""):
                continue
            args[pname] = value
            print(f"[TOOL] {name} 参数补位（契约声明 slot={slot}）: {pname}={value}")
        return args

    def __getitem__(self, name: str) -> dict:
        return self.registry[name]

    def __iter__(self):
        return iter(self.registry)

    def __len__(self) -> int:
        return len(self.registry)


class WriteToolRegistry(set):
    """写操作工具注册表：既是可枚举集合，也负责启动期契约校验。"""

    def register(self, name: str) -> None:
        self.add(str(name))

    def names(self) -> list[str]:
        return sorted(self)

    def validate(self, tools: ToolRegistry) -> None:
        errors: list[str] = []
        for name in self.names():
            spec = tools.get(name)
            if spec is None:
                errors.append(f"写工具 {name} 不在 TOOL_REGISTRY")
                continue
            if "requires_confirmation" not in spec:
                errors.append(f"写工具 {name} 未声明 requires_confirmation")
            elif not isinstance(spec.get("requires_confirmation"), bool):
                errors.append(f"写工具 {name} 的 requires_confirmation 必须是 bool")
        for name, spec in tools.items():
            if (isinstance(spec, dict)
                    and spec.get("requires_confirmation") is True
                    and name not in self):
                errors.append(f"工具 {name} 声明需要确认但不在 WRITE_TOOLS")
        if errors:
            raise ValueError("写工具注册表校验失败：" + "；".join(errors))


class IntentRouteRegistry(Mapping):
    """确定性意图路由注册表：intent → (tag, injected handler)。"""

    def __init__(self, routes: dict | None = None):
        self._routes: dict[str, tuple[str, Any]] = {}
        for intent, route in (routes or {}).items():
            self.register(intent, route[0], route[1])

    def register(self, intent: str, tag: str, handler) -> None:
        if intent in self._routes:
            raise ValueError(f"意图路由重复注册: {intent}")
        if not str(intent or "").strip():
            raise ValueError("意图名不能为空")
        if not str(tag or "").strip():
            raise ValueError(f"意图 {intent} 的 tag 不能为空")
        if not callable(handler):
            raise TypeError(f"意图 {intent} 的 handler 不可调用")
        self._routes[str(intent)] = (str(tag), handler)

    def names(self) -> list[str]:
        return sorted(self._routes)

    def validate(self) -> None:
        errors: list[str] = []
        for intent in self.names():
            route = self._routes.get(intent)
            if not isinstance(route, tuple) or len(route) != 2:
                errors.append(f"意图 {intent} 的路由不是 (tag, handler)")
                continue
            tag, handler = route
            if not str(tag or "").strip():
                errors.append(f"意图 {intent} 的 tag 为空")
            if not callable(handler):
                errors.append(f"意图 {intent} 的 handler 不可调用")
        if errors:
            raise ValueError("意图路由注册表校验失败：" + "；".join(errors))

    def __getitem__(self, intent: str):
        return self._routes[intent]

    def __iter__(self):
        return iter(self._routes)

    def __len__(self) -> int:
        return len(self._routes)
