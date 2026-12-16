# -*- coding: utf-8 -*-
"""I1 单出口的静态裁决：谁定义传输、谁才能调用它。

`tests/test_single_send_exit.py`（pytest）与 `tests/run_verified.py`（黄金用例）
都读这一份实现，避免守卫规则本身出现第二个副本。
"""
from __future__ import annotations

import ast
from pathlib import Path

SKIP_DIRS = {"tests", "evals", "docs", "node_modules", "__pycache__"}


def _defines_send_reply(tree: ast.Module) -> bool:
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "send_reply"
        for node in ast.walk(tree))


def _calls_send_reply(tree: ast.Module) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "id", None) or getattr(func, "attr", None)
        if name == "send_reply":
            lines.append(node.lineno)
    return sorted(lines)


def production_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*.py"):
        if path.relative_to(root).parts[0] in SKIP_DIRS:
            continue
        files.append(path)
    return files


def violations(root: Path) -> list[str]:
    """返回 `文件:行号` 列表：这些位置绕过 compose 直调了传输层。"""
    found: list[str] = []
    for path in production_files(root):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        if _defines_send_reply(tree):
            continue  # 传输实现自己（含 bot.py 的本地 aiohttp 版）
        for lineno in _calls_send_reply(tree):
            found.append(f"{path.relative_to(root)}:{lineno}")
    return found
