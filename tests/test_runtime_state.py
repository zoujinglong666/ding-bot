# -*- coding: utf-8 -*-
"""回归：入站网关缓存、模块级状态 FIFO 裁剪、群 ID 单事件循环解析。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot as rb  # noqa: E402


class TestInboundGatewayCache(unittest.TestCase):
    """批次2：网关应复用，仅在配置/绑定群变化时重建。"""

    def test_reused_and_rebuilt(self) -> None:
        old_bound = rb._bound_group
        old_cache, old_key = rb._gateway_cache, rb._gateway_key
        try:
            rb._gateway_cache, rb._gateway_key = None, None
            rb._bound_group = "cidA"
            self.assertIs(rb._inbound_gateway(), rb._inbound_gateway())
            first = rb._inbound_gateway()
            rb._bound_group = "cidB"
            self.assertIsNot(first, rb._inbound_gateway())
        finally:
            rb._bound_group = old_bound
            rb._gateway_cache, rb._gateway_key = old_cache, old_key


class TestPruneFIFO(unittest.TestCase):
    """批次2：状态表裁剪应淘汰最旧条目，而不是随机 set.pop。"""

    def test_skip_logged_fifo(self) -> None:
        old = rb._skip_logged
        size = rb._ROUTE_STATE_MAX
        rb._skip_logged = {f"c{i}": None for i in range(size + 5)}
        try:
            rb._prune_global_state()
            self.assertEqual(len(rb._skip_logged), size)
            self.assertNotIn("c0", rb._skip_logged)
            self.assertIn(f"c{size + 4}", rb._skip_logged)
        finally:
            rb._skip_logged = old


class TestStateDirIsolation(unittest.TestCase):
    """2026-12-16：`python -m pytest` 下 argv[0] 指向 site-packages/pytest/__main__.py，
    旧判定漏了这种入口，测试直接写了生产 agent_logs.sqlite。"""

    def test_pytest_process_is_recognized(self) -> None:
        from app.agent_core import state_paths
        self.assertTrue(state_paths._is_test_process())
        self.assertNotEqual(state_paths.state_dir().resolve(), state_paths.ROOT.resolve())

    def test_module_entry_detected_by_argv(self) -> None:
        from app.agent_core import state_paths
        old = sys.argv[:]
        sys.argv[:] = [r"C:\Python311\Lib\site-packages\pytest\__main__.py", "x"]
        try:
            self.assertTrue(state_paths._is_test_process())
        finally:
            sys.argv[:] = old

    def test_unittest_discover_process_is_recognized(self) -> None:
        import tempfile

        from app.agent_core import state_paths
        old = sys.argv[:]
        discover_entry = Path(tempfile.gettempdir()) / "unittest" / "__main__.py"
        sys.argv[:] = [str(discover_entry), "discover", "-s", "tests"]
        try:
            self.assertTrue(state_paths._is_test_process())
        finally:
            sys.argv[:] = old

    def test_unittest_dash_m_argv0_is_recognized(self) -> None:
        from app.agent_core import state_paths
        old = sys.argv[:]
        sys.argv[:] = ["python.exe -m unittest", "discover", "-s", "tests"]
        try:
            self.assertTrue(state_paths._is_test_process())
        finally:
            sys.argv[:] = old


class TestResolveGroupIds(unittest.TestCase):
    """批次2：群 ID 解析在同一个事件循环内完成。"""

    def test_short_ids_resolved(self) -> None:
        async def fake(gid: str) -> str:
            return "cidFULL" + gid

        with patch.object(rb, "resolve_full_cid", fake):
            out = asyncio.run(rb._resolve_group_ids(["a", "b"]))
        self.assertEqual(out, ["cidFULLa", "cidFULLb"])

    def test_full_ids_pass_through(self) -> None:
        with patch.object(rb, "resolve_full_cid", side_effect=AssertionError("不应调用")):
            out = asyncio.run(rb._resolve_group_ids(["cidX", "cidY"]))
        self.assertEqual(out, ["cidX", "cidY"])


if __name__ == "__main__":
    unittest.main()
