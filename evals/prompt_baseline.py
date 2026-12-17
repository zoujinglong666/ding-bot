# -*- coding: utf-8 -*-
"""提示词基线固化：对源码中的静态提示词做 hash，防止无感知漂移。

用法：
    python -X utf8 evals/prompt_baseline.py --update   # 有意修改提示词后更新基线
    python -X utf8 evals/prompt_baseline.py --check    # CI 门禁：漂移即退出 1

只采集可静态确定的字符串字面量 / f-string 模板；运行时拼接的内容不入库。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASELINE_PATH = Path(__file__).resolve().with_name("prompt_baseline.json")
VERSION = 1
MIN_CHARS = 40
SOURCE_GLOBS = ("*.py", "app/**/*.py", "agent_core/*.py", "langchain_bridge/*.py")
EXCLUDED_MARKERS = ("TTL", "VERSION", "CACHE", "HASH", "SOURCE", "COUNT", "PROMPT_VERSION")


def _is_prompt_name(name: str) -> bool:
    upper = name.upper()
    if any(marker in upper for marker in EXCLUDED_MARKERS):
        return False
    return "PROMPT" in upper or upper.endswith("_SYSTEM")


def _literal_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                expr = ast.unparse(value.value)
                conv = f"!{value.conversion}" if value.conversion != -1 else ""
                spec = ""
                if value.format_spec is not None:
                    spec_text = _literal_text(value.format_spec)
                    spec = f":{spec_text}" if spec_text is not None else ""
                parts.append("{" + expr + conv + spec + "}")
            else:
                return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _literal_text(node.left)
        right = _literal_text(node.right)
        if left is not None and right is not None:
            return left + right
    return None


class _PromptVisitor(ast.NodeVisitor):
    def __init__(self, module: str) -> None:
        self.module = module
        self.scope: list[str] = []
        self.items: dict[str, dict] = {}

    def _visit_scope(self, node: ast.AST, name: str) -> None:
        self.scope.append(name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scope(node, node.name)

    def _record(self, name: str, value: ast.AST) -> None:
        if not _is_prompt_name(name):
            return
        text = _literal_text(value)
        if text is None or len(text.strip()) < MIN_CHARS:
            return
        scope = ".".join(self.scope) or "<module>"
        key = f"{self.module}:{scope}:{name}"
        if key in self.items:
            suffix = 2
            while f"{key}~{suffix}" in self.items:
                suffix += 1
            key = f"{key}~{suffix}"
        self.items[key] = {
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "chars": len(text),
        }

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._record(target.id, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.value is not None:
            self._record(node.target.id, node.value)
        self.generic_visit(node)


def collect_prompts(root: Path = ROOT) -> dict[str, dict]:
    """按确定顺序收集源码里的静态提示词。"""
    paths: set[Path] = set()
    for pattern in SOURCE_GLOBS:
        paths.update(root.glob(pattern))
    items: dict[str, dict] = {}
    for path in sorted(paths):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        module = path.relative_to(root).as_posix()
        visitor = _PromptVisitor(module)
        visitor.visit(tree)
        items.update(visitor.items)
    return dict(sorted(items.items()))


def make_baseline(items: dict[str, dict] | None = None) -> dict:
    current = items if items is not None else collect_prompts()
    return {"version": VERSION, "algorithm": "sha256", "items": current}


def load_baseline(path: Path = BASELINE_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError("提示词基线版本不匹配")
    return data


def compare_baseline(current: dict[str, dict], baseline: dict) -> list[str]:
    old = baseline.get("items") or {}
    problems: list[str] = []
    for key in sorted(set(old) - set(current)):
        problems.append(f"提示词已删除：{key}")
    for key in sorted(set(current) - set(old)):
        problems.append(f"新增提示词未登记：{key}")
    for key in sorted(set(current) & set(old)):
        new_hash = str(current[key].get("sha256") or "")
        old_hash = str(old[key].get("sha256") or "")
        if new_hash != old_hash:
            problems.append(
                f"提示词已变更：{key} ({old_hash[:12]} → {new_hash[:12]})")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="提示词 hash 基线")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--update", action="store_true", help="用当前源码覆盖基线")
    group.add_argument("--check", action="store_true", help="校验当前源码与基线一致")
    args = parser.parse_args()

    current = collect_prompts()
    if args.update:
        baseline = make_baseline(current)
        with open(BASELINE_PATH, "w", encoding="utf-8") as fh:
            json.dump(baseline, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        print(f"[BASELINE] 已写入 {BASELINE_PATH}（{len(current)} 条提示词）")
        return 0

    problems = compare_baseline(current, load_baseline())
    print(f"[PROMPT] 当前 {len(current)} 条静态提示词")
    for problem in problems:
        print(f"[DRIFT] {problem}")
    if problems:
        print("[GATE] 未通过：提示词漂移；如为有意修改请执行 --update")
        return 1
    print("[GATE] 通过：提示词与基线一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
