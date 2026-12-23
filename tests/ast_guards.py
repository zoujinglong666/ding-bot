# -*- coding: utf-8 -*-
"""AST 静态不变量：实现唯一一处，属性套件与黄金用例共用。

为什么单独抽出来（2026-12-23）：
这两条不变量原本只写在 `tests/properties/test_invariants.py` 里，而仓库约定的
pytest 命令带 `--ignore=tests/properties` —— 也就是说**标准回归根本跑不到它们**，
守卫等于形同虚设（2026-12-23 实测：两条在 HEAD 上就已失败，长期没人看见）。

现在：
- 实现只在这里一份（属性套件与黄金用例都调用它，不各写一遍扫描逻辑）；
- 黄金用例把它接进标准回归（`tests/run_verified.py`），失败会立刻暴露。

两条不变量：
1. `zip(...)` 必须显式声明 `strict=`——长度假设要么相等（strict=True），
   要么允许不等（strict=False），不许靠默认的「静默截断」。
2. `asyncio.create_task` 只允许出现在 `spawn()` 内——后台任务的强引用与异常
   落日志只有一个入口，否则任务可能被 GC、异常会变成无人读取的
   "Task exception was never retrieved"。
"""
from __future__ import annotations

import ast
from pathlib import Path


def find_bare_zip_calls(root: Path) -> list[str]:
    """全仓未显式声明 strict 的 zip 调用，返回 "相对路径:行号"。"""
    bad: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "zip"
                    and not any(k.arg == "strict" for k in node.keywords)):
                bad.append(f"{path.relative_to(root).as_posix()}:{node.lineno}")
    return bad


def find_unguarded_create_task(path: Path) -> list[int]:
    """指定文件里出现在 spawn() 之外的 asyncio.create_task 行号。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    bad: list[int] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_task"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "asyncio"):
            continue
        owner = node
        while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = parents[owner]
        if not (isinstance(owner, ast.FunctionDef) and owner.name == "spawn"):
            bad.append(node.lineno)
    return bad
