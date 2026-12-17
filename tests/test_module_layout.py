# -*- coding: utf-8 -*-
"""目录与数据路径守卫。

- 根目录不允许保留业务模块或兼容 shim，所有 Python 代码都在 app/ 下；
- 旧顶层包 agent_core / langchain_bridge 不得复活；
- 运行时数据文件锚定项目根目录，而不是随代码迁移落到 app/ 下。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestPackageLayout(unittest.TestCase):
    def test_no_python_modules_in_project_root(self) -> None:
        root_py = sorted(p.name for p in ROOT.glob("*.py"))
        self.assertEqual(root_py, [], f"根目录不应再有 .py 文件: {root_py}")

    def test_legacy_top_level_packages_removed(self) -> None:
        self.assertFalse((ROOT / "agent_core").exists())
        self.assertFalse((ROOT / "langchain_bridge").exists())
        self.assertTrue((ROOT / "app/agent_core/state_paths.py").is_file())
        self.assertTrue((ROOT / "app/langchain_bridge/chains.py").is_file())

    def test_all_entry_modules_live_in_app(self) -> None:
        expected = [
            "app/runtime/reply_bot.py",
            "app/runtime/bot.py",
            "app/runtime/health_report.py",
            "app/memory/memory_cli.py",
            "app/integrations/gitlab_merge_cli.py",
        ]
        for rel in expected:
            self.assertTrue((ROOT / rel).is_file(), rel)


class TestRootDataPaths(unittest.TestCase):
    def test_runtime_data_files_anchor_to_project_root(self) -> None:
        from app.config import group_config
        from app.runtime import pipeline_service, reply_bot
        from app.tools import directory_tools, product_links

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
