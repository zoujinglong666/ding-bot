# -*- coding: utf-8 -*-
"""运行态数据文件（SQLite / JSON）的唯一路径来源。

为什么必须集中：这些文件原本在 6 个模块里各自拼路径、各自 getenv，测试与诊断脚本
一跑就直接写生产库——2026-12-08 一次自检把 agent_logs.sqlite 写了 7MB，histories.json
里也留下了 `verified-prompt 测试用户` 这类测试会话。同一个"数据落在哪"的判断散落多处，
必然漏掉某一处。

统一规则（优先级从高到低）：
1. 单文件覆盖：AGENT_LOG_DB / MEMORY_DB_PATH / SPEAK_GATE_DB / FEEDBACK_DB /
   AFFECT_DB / V2_OUTBOX_DB / AGENT_HISTORY_FILE（保持既有兼容）；
2. AGENT_STATE_DIR：把全部落盘数据整体搬到指定目录；
3. 测试进程（入口在 tests/ 下、入口文件名以 test_ 开头，或 `python -m unittest/pytest`）：
   自动落到临时目录，测试数据永远不进生产库；
4. 都没有才落仓库根目录（生产默认行为不变）。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_TEST_STATE_DIR: str | None = None


def _is_test_process() -> bool:
    """入口是不是测试/自检进程。

    生产入口固定是 reply_bot.py / bot.py，判定不会误伤。
    必须同时覆盖 `python tests/xxx.py`、`python -m unittest ...` 与 pytest：
    2026-12-09 属性测试用 `python -m unittest` 启动，argv[0] 是标准库里的
    unittest/__main__.py，只看脚本名会漏判，结果又往生产库写了 1382 行日志。
    """
    # pytest 在用例执行期会设置该变量；导入期（收集模块）还没有，因此下面还要看 argv。
    if os.getenv("PYTEST_CURRENT_TEST", "").strip():
        return True
    if len(sys.argv) > 1:
        module = sys.argv[1]
        if module in ("unittest", "pytest", "hypothesis") or module.startswith("tests."):
            return True
    argv = sys.argv[0] if sys.argv else ""
    if not argv or argv.startswith("-"):
        return False
    script = Path(argv).resolve()
    if (script.parent.name == "tests"
            or script.name.startswith("test_")
            or script.name.lower() in ("pytest", "py.test", "pytest.exe", "py.test.exe")):
        return True
    # `python -m pytest` 的 argv[0] 是 site-packages/pytest/__main__.py：
    # 只看脚本名会漏判，测试就会直接写生产库（2026-12-16 回放器自检踩到）。
    if "site-packages" in script.parts and "pytest" in script.parts:
        return True
    return False


def state_dir() -> Path:
    """状态文件根目录：AGENT_STATE_DIR > 测试进程临时目录 > 仓库根目录。"""
    global _TEST_STATE_DIR
    raw = os.getenv("AGENT_STATE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    if _is_test_process():
        if _TEST_STATE_DIR is None:
            _TEST_STATE_DIR = tempfile.mkdtemp(prefix="agent-test-state-")
        return Path(_TEST_STATE_DIR)
    return ROOT


def state_path(filename: str, env_key: str = "") -> Path:
    """解析某个状态文件的真实路径（具体文件的环境变量优先于 AGENT_STATE_DIR）。"""
    if env_key:
        override = os.getenv(env_key, "").strip()
        if override:
            return Path(override).expanduser()
    return state_dir() / filename
