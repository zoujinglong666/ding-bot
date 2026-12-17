# -*- coding: utf-8 -*-
"""目录分层守卫：根目录只留兼容 shim，运行时数据路径锚定项目根目录。"""
from __future__ import annotations

import importlib
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHIM_RE = re.compile(r"^from (app\.[\w.]+) import (\w+) as _impl$", re.M)


class TestRootShims(unittest.TestCase):
    def test_root_modules_are_shims_aliasing_app_implementation(self) -> None:
        shims: dict[str, str] = {}
        for path in sorted(ROOT.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            match = SHIM_RE.search(source)
            self.assertIsNotNone(match, f"{path.name} 不是兼容 shim")
            target = f"{match.group(1)}.{match.group(2)}"
            legacy = importlib.import_module(path.stem)
            impl = importlib.import_module(target)
            self.assertIs(legacy, impl, f"{path.name} 与 {target} 不是同一模块对象")
            shims[path.stem] = target
        self.assertGreaterEqual(len(shims), 30)
        self.assertIn("app/runtime/reply_bot.py", {
            Path(importlib.import_module(target).__file__).resolve()
            .relative_to(ROOT).as_posix() for target in shims.values()})
        self.assertFalse((ROOT / "agent_core").exists())
        self.assertFalse((ROOT / "langchain_bridge").exists())
        self.assertTrue((ROOT / "app/agent_core/state_paths.py").is_file())
        self.assertTrue((ROOT / "app/langchain_bridge/chains.py").is_file())

    def test_patch_on_legacy_name_hits_implementation(self) -> None:
        import app.runtime.reply_bot as impl

        sentinel = object()
        with patch("reply_bot._LEGACY_SHIM_PROBE", sentinel, create=True):
            self.assertIs(getattr(impl, "_LEGACY_SHIM_PROBE"), sentinel)
        self.assertFalse(hasattr(impl, "_LEGACY_SHIM_PROBE"))


class TestRootDataPaths(unittest.TestCase):
    def test_runtime_data_files_anchor_to_project_root(self) -> None:
        import directory_tools
        import group_config
        import pipeline_service
        import product_links
        import reply_bot

        expected = {
            "group_config.DEFAULT_GROUPS_FILE": (
                group_config.DEFAULT_GROUPS_FILE, ROOT / "groups.json"),
            "directory_tools._GENDER_FILE": (
                directory_tools._GENDER_FILE,
                ROOT / "data" / "employee_gender.json"),
            "pipeline_service.GITLAB_STATE_FILE": (
                pipeline_service.GITLAB_STATE_FILE, ROOT / "gitlab_state.json"),
            "pipeline_service.BUILD_STATE_FILE": (
                pipeline_service.BUILD_STATE_FILE, ROOT / "build_state.json"),
            "product_links.PRODUCT_LINKS_FILE": (
                product_links.PRODUCT_LINKS_FILE, ROOT / "product_links.json"),
            "reply_bot.RUNTIME_STATE_FILE": (
                reply_bot.RUNTIME_STATE_FILE, ROOT / "runtime_state.json"),
            "reply_bot.METRICS_FILE": (
                reply_bot.METRICS_FILE, ROOT / "metrics.json"),
            "reply_bot.HEALTH_FILE": (
                reply_bot.HEALTH_FILE, ROOT / "health.json"),
            "reply_bot._REMINDER_OPS_LOG": (
                reply_bot._REMINDER_OPS_LOG, ROOT / "reminder_ops.jsonl"),
            "reply_bot.APPROVAL_NOTIFY_STATE": (
                reply_bot.APPROVAL_NOTIFY_STATE, ROOT / "approval_state.json"),
            "reply_bot.ZENTAO_STATE_FILE": (
                reply_bot.ZENTAO_STATE_FILE, ROOT / "zentao_state.json"),
        }
        self.assertEqual(Path(group_config.ROOT).resolve(), ROOT.resolve())
        for name, (raw_path, want) in expected.items():
            path = Path(raw_path).resolve()
            self.assertEqual(path, want.resolve(), f"{name} 落点错位: {path}")


if __name__ == "__main__":
    unittest.main()
