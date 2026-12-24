# -*- coding: utf-8 -*-
"""P0 黄金：同一状态目录只允许一个 reply_bot 进程监听事件流（I1 入站前提）。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.single_instance import acquire_instance_lock  # noqa: E402

_CHILD = (
    "import sys; "
    "sys.path.insert(0, sys.argv[1]); "
    "from app.agent_core.single_instance import acquire_instance_lock; "
    "f = acquire_instance_lock(sys.argv[2]); "
    "print('OK' if f else 'DENIED'); "
    "sys.exit(0 if f else 2)"
)


def _child(lock_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", _CHILD, str(ROOT), str(lock_path)],
        capture_output=True, text=True, timeout=20)


class TestSingleInstance(unittest.TestCase):
    def test_only_one_process_holds_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reply_bot.lock"
            holder = acquire_instance_lock(path)
            self.assertIsNotNone(holder, "首个实例必须拿到锁")
            try:
                denied = _child(path)
                self.assertEqual(denied.returncode, 2, denied.stdout + denied.stderr)
                self.assertIn("DENIED", denied.stdout)
            finally:
                holder.close()
            allowed = _child(path)
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            self.assertIn("OK", allowed.stdout)


if __name__ == "__main__":
    unittest.main()
