# -*- coding: utf-8 -*-
"""受限计算沙箱：可枚举 / 可验证的问题交给代码执行，LLM 只负责表述。

这是能力型方案，而不是题型规则匹配：给模型一个通用的「算一遍」工具，
允许纯计算模块与内置函数，静态校验 AST，运行时限制步数与时长，
阻断文件 / 网络 / 进程 / 属性逃逸。
"""
from __future__ import annotations

import ast
import builtins
import importlib
import queue
import re
import sys
import threading
from typing import Any

MAX_STEPS = 120_000
MAX_OUTPUT_CHARS = 4000
MAX_CODE_CHARS = 8000
DEFAULT_TIMEOUT = 8

ALLOWED_MODULES = frozenset({
    "itertools", "math", "collections", "functools",
    "statistics", "decimal", "fractions", "datetime", "string",
    "unicodedata", "random", "re", "json", "hashlib", "base64",
    "bisect", "heapq", "operator", "copy", "dataclasses",
})
ALLOWED_MODULES_TEXT = ", ".join(sorted(ALLOWED_MODULES))

# 白名单模块在运行时内部会惰性 import 的 stdlib 依赖（由 C/Python 标准库自身发起，
# 不是用户代码写的 import）。用户代码的 `import time` 等仍被 `_validate` 的 AST 白名单
# 拒绝（t12062027：datetime.date.strftime 内部 PyImport_ImportModule("time")、
# datetime.strptime 内部 PyImport_ImportModule("_strptime")，它们会借用当前调用帧的
# builtins.__import__，从而撞上沙箱导入门禁）。
_INTERNAL_IMPORT_ALLOW = frozenset({"time", "_strptime"})


def _preload_allowed_modules() -> None:
    """启动时用宿主真实 builtins 预加载白名单模块。

    避免白名单模块首次在沙箱线程内加载时，其模块级依赖（如 re 的 enum）
    被误算到用户代码的导入门禁上。
    """
    for name in sorted(ALLOWED_MODULES):
        try:
            importlib.import_module(name)
        except Exception:
            pass


_preload_allowed_modules()

SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs, "all": all, "any": any, "bin": bin, "bool": bool,
    "bytes": bytes, "chr": chr, "dict": dict, "divmod": divmod,
    "enumerate": enumerate, "filter": filter, "float": float,
    "format": format, "frozenset": frozenset, "hex": hex, "int": int,
    "len": len, "list": list, "map": map, "max": max, "min": min,
    "oct": oct, "ord": ord, "pow": pow, "range": range, "repr": repr,
    "reversed": reversed, "round": round, "set": set, "slice": slice,
    "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    # 仅供 class 语句编译期查找（用户代码不能直接写 __build_class__，
    # _validate 仍禁止访问特殊变量）；不增加任何文件/网络能力。
    "__build_class__": builtins.__build_class__,
}

_ALLOWED_NODES = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign,
    ast.FunctionDef, ast.Return, ast.If, ast.For, ast.While,
    ast.Break, ast.Continue, ast.Pass, ast.Delete,
    ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.comprehension,
    ast.Lambda, ast.arguments, ast.arg,
    ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp,
    ast.Call, ast.keyword,
    ast.Name, ast.Load, ast.Store, ast.Del, ast.Constant,
    ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Subscript, ast.Slice,
    ast.Assert, ast.Try, ast.ExceptHandler, ast.Raise,
    ast.Import, ast.ImportFrom, ast.alias, ast.NamedExpr,
    ast.JoinedStr, ast.FormattedValue, ast.Global, ast.Nonlocal,
    ast.Starred, ast.ClassDef,
    ast.operator, ast.boolop, ast.unaryop, ast.cmpop, ast.expr_context,
)


class CalculationError(Exception):
    """沙箱拒绝或计算失败；消息对用户可读。"""


class _StepExceeded(Exception):
    pass


_FORMAT_ATTRS = frozenset({"format", "format_map"})
# format 字符串里的属性/下标访问不经过 AST 的 ast.Attribute 校验，
# 运行时可取到 __class__/__mro__/__subclasses__（实测可枚举 69 个子类）。
# 覆盖 '{0.__class__}'、'{0[__class__]}'、'{0.__init__.__globals__}' 等形态。
_FORMAT_FIELD_RE = re.compile(r"\{[^{}]*(\.|__)[^{}]*\}")


def _format_templates(node: ast.Call) -> list[str]:
    """取 format/format_map 的格式串：接收者常量 + 首个字符串参数。"""
    out: list[str] = []
    func = node.func
    if isinstance(func, ast.Attribute):
        recv = func.value
        if isinstance(recv, ast.Constant) and isinstance(recv.value, str):
            out.append(recv.value)
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.append(arg.value)
    return out


def _validate(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom):
                roots = [(node.module or "").split(".")[0]]
            else:
                roots = [alias.name.split(".")[0] for alias in node.names]
            for root in roots:
                if root not in ALLOWED_MODULES:
                    raise CalculationError(
                        f"不允许导入 {root or '空模块'}；"
                        f"仅允许：{ALLOWED_MODULES_TEXT}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in _FORMAT_ATTRS:
            for template in _format_templates(node):
                if _FORMAT_FIELD_RE.search(template):
                    raise CalculationError(
                        f"禁止在 format 字段里做属性/下标访问（会绕过沙箱属性校验）："
                        f"{template[:60]}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise CalculationError(f"禁止访问特殊属性 {node.attr}")
        elif isinstance(node, ast.Name):
            if (node.id.startswith("__") and node.id.endswith("__")
                    and node.id != "__name__"):
                raise CalculationError(f"禁止访问特殊变量 {node.id}")
        elif not isinstance(node, _ALLOWED_NODES):
            raise CalculationError(f"不支持的语法：{type(node).__name__}")


def _safe_import(name: str, globals=None, locals=None, fromlist=(), level=0):
    root = (name or "").split(".")[0]
    if root not in ALLOWED_MODULES and root not in _INTERNAL_IMPORT_ALLOW:
        raise CalculationError(
            f"不允许导入模块 {name}；仅允许：{ALLOWED_MODULES_TEXT}")
    return builtins.__import__(name, globals, locals, fromlist, level)


def _format(value: Any) -> str:
    try:
        text = str(value)
    except Exception as exc:  # pragma: no cover - 极端对象
        return f"<结果无法转字符串：{exc}>"
    return (text if len(text) <= MAX_OUTPUT_CHARS
            else text[:MAX_OUTPUT_CHARS] + "…（结果已截断）")


def _execute(code_obj: Any, data: Any = None) -> str:
    printed: list[str] = []
    printed_chars = [0]

    def _print(*args: Any, sep: str = " ", end: str = "\n") -> None:
        line = sep.join(str(a) for a in args) + end
        if printed_chars[0] < MAX_OUTPUT_CHARS:
            printed.append(line[:MAX_OUTPUT_CHARS - printed_chars[0]])
            printed_chars[0] += len(printed[-1])

    safe_globals: dict[str, Any] = {
        "__builtins__": {**SAFE_BUILTINS, "__import__": _safe_import},
        "__name__": "__calc__",
        "print": _print,
        "result": None,
    }
    if data is not None:
        safe_globals["data"] = data
    steps = [0]

    def _trace(frame, event, arg):
        steps[0] += 1
        if steps[0] > MAX_STEPS:
            raise _StepExceeded()
        return _trace

    previous = sys.gettrace()
    sys.settrace(_trace)
    try:
        exec(code_obj, safe_globals)
    finally:
        sys.settrace(previous)

    chunks: list[str] = []
    if printed:
        chunks.append("".join(printed).rstrip())
    value = safe_globals.get("result")
    if value is not None:
        chunks.append("结果: " + _format(value))
    if not chunks:
        return "代码已执行，但没有输出；请用 print(...) 或把结果赋值给 result 变量。"
    return "\n".join(chunks)[:MAX_OUTPUT_CHARS]


def run(code: str, timeout: int = DEFAULT_TIMEOUT, data: Any = None) -> str:
    """执行受限代码并返回可读结果；任何拒绝 / 失败都抛 CalculationError。

    `data` 可传入上一步工具产出的结构化 JSON（只作为变量 `data` 暴露，不提供
    文件/网络/外部变量访问能力）。
    """
    source = str(code or "").strip()
    if not source:
        raise CalculationError("代码为空")
    if len(source) > MAX_CODE_CHARS:
        raise CalculationError(f"代码过长（上限 {MAX_CODE_CHARS} 字符）")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise CalculationError(f"语法错误：{exc.msg}（第 {exc.lineno} 行）") from exc
    _validate(tree)
    code_obj = compile(tree, "<calc>", "exec")

    box: queue.Queue = queue.Queue(maxsize=1)

    def _worker() -> None:
        try:
            box.put(("ok", _execute(code_obj, data)))
        except BaseException as exc:
            box.put(("err", exc))

    threading.Thread(target=_worker, name="calc-sandbox", daemon=True).start()
    try:
        kind, value = box.get(timeout=timeout)
    except queue.Empty as exc:
        raise CalculationError(f"计算超时（>{timeout}s）") from exc
    if kind == "err":
        if isinstance(value, _StepExceeded):
            raise CalculationError(
                f"执行步数超过 {MAX_STEPS}，已中止（检查是否有死循环）")
        if isinstance(value, NameError) and "globals" in str(value):
            raise CalculationError(
                "计算代码不能访问外部变量或 globals；"
                "请把上一步工具结果里的数字/名单原样写进 code 再计算")
        raise value
    return str(value)
