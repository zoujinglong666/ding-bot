# -*- coding: utf-8 -*-
"""P1 等价性回归：已冻结的黄金录音，重放结果必须与基线逐字一致。

夹具（`tests/fixtures/replay/p1_turns.jsonl`）是在 P1 发送收敛**之前**录的：
脚本化模型 + 假工具 + 成功投递，覆盖普通答复、实现细节拒答、多任务、
模型故障告知、澄清五类出口。基线（`p1_baseline.json`）由重构前的代码重放产出。

以后任何人改动发送链路，只要改变了「发几条 / 发给谁 / 发什么 / 调了哪些工具 /
抛没抛异常」，这里都会阻断。提示词变化会产生 `request_drift`（warn），
不影响本用例的判定——P1 保护的是对外行为，不是提示词逐字不变。

重新录制（仅在**故意**改变对外行为时）::

    python -X utf8 tests/replay_fixtures.py
    python -X utf8 -m app.agent_core.replay replay --cassette tests/fixtures/replay/p1_turns.jsonl \
        --out tests/fixtures/replay/p1_baseline.json --strict
"""
from __future__ import annotations

import asyncio
import unittest
from pathlib import Path

from app.agent_core.replay import cassette, diff, runner
from app.agent_core.replay.cli import _load_outcomes
from app.agent_core.replay.findings import BLOCKING

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "replay" / "p1_turns.jsonl"
BASELINE = ROOT / "tests" / "fixtures" / "replay" / "p1_baseline.json"


class P1ReplayEquivalenceTest(unittest.TestCase):
    def test_sends_equal_baseline(self):
        cassette_data = cassette.Cassette.load(FIXTURE)
        outcomes = asyncio.run(runner.replay_all(cassette_data, strict=True))
        baseline = _load_outcomes(str(BASELINE))

        self.assertEqual(len(outcomes), len(baseline),
                         "录音回合数与基线不一致：夹具被改过却没有重建基线")
        findings = []
        for left, right in zip(baseline, outcomes, strict=True):
            self.assertEqual(left.question, right.question)
            findings.extend(diff.diff_outcomes(left, right))

        blocking = [f for f in findings if f.severity == BLOCKING]
        self.assertEqual(
            blocking, [],
            "发送行为与基线不一致（P1 要求逐字等价）：\n  "
            + "\n  ".join(str(f) for f in blocking))
        self.assertEqual([o.unmatched for o in outcomes],
                         [[]] * len(outcomes),
                         "回放出现录音里没有的调用，说明执行链被改过")


if __name__ == "__main__":
    unittest.main()
