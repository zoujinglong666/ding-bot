# -*- coding: utf-8 -*-
"""P0 真实任务集与任务级评分器（先失败后修复的验收用例）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestRealTaskDataset(unittest.TestCase):
    def test_dataset_is_real_and_clean(self) -> None:
        from evals.task_dataset import load_raw, validate_dataset

        data = load_raw()
        meta = data.get("metadata") or {}
        self.assertIs(meta.get("real"), True)
        self.assertTrue(str(meta.get("source") or "").strip())
        self.assertTrue(str(meta.get("note") or "").strip())
        problems, warnings = validate_dataset(data)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [], "真实集不应再出现「非真实/模板」警告")

    def test_cases_carry_real_sources(self) -> None:
        from evals.task_dataset import load_cases

        for case in load_cases():
            self.assertTrue(str(case.get("source") or "").strip(),
                            f"{case.get('id')} 缺真实来源标注")
            self.assertTrue(str(case.get("notes") or "").strip(),
                            f"{case.get('id')} 缺事故说明")
        multi_turn = [c for c in load_cases() if c["category"] == "multi_turn_followup"]
        self.assertTrue(all(len(c["turns"]) >= 2 for c in multi_turn))


class TestTaskEval(unittest.TestCase):
    def test_selftest(self) -> None:
        from evals.task_eval import selftest

        result = selftest()
        self.assertIn("ok=True", result)
        self.assertIn("problems=[]", result)

    def test_metrics_and_full_gate(self) -> None:
        from evals.task_eval import evaluate, gate_report

        cases = [
            {
                "id": "c1",
                "required_actions": ["locate_build", "read_log"],
                "forbidden_actions": ["group_log"],
                "evidence_required": ["build_status", "log_snippet"],
                "expected_terminal": "SUCCESS",
                "sub_questions": ["查构建", "读日志"],
                "plan": [{"tool": "jenkins_log"}],
                "required_plan_steps": 1,
                "failure_scenarios": 0,
            },
        ]
        good = {
            "id": "c1",
            "actions": ["locate_build", "read_log"],
            "evidence": ["build_status", "log_snippet"],
            "terminal": "SUCCESS",
            "covered_sub_questions": ["查构建", "读日志"],
            "plan_steps": [{"tool": "jenkins_log", "valid": True}],
            "tool_calls": [{"tool": "jenkins_log", "args_ok": True}],
            "recovered_failures": 0,
            "failed_calls": 0,
            "latency_ms": 1200,
            "tokens": 900,
        }
        report = evaluate(cases, {"c1": good})
        self.assertEqual(report["pass_rate"], 1.0)
        self.assertEqual(report["forbidden_rate"], 0.0)
        self.assertEqual(report["evidence_coverage_rate"], 1.0)
        self.assertEqual(report["decomposition_coverage_rate"], 1.0)
        self.assertEqual(report["plan_valid_rate"], 1.0)
        self.assertEqual(report["tool_arg_success_rate"], 1.0)
        self.assertTrue(gate_report(report)["ok"])

        bad = dict(good, actions=["locate_build"], evidence=["build_status"],
                   terminal="FAILED", covered_sub_questions=["查构建"],
                   plan_steps=[{"tool": "x", "valid": False}],
                   tool_calls=[{"tool": "x", "args_ok": False}],
                   failed_calls=1, recovered_failures=0, latency_ms=5000, tokens=8000)
        bad_report = evaluate(cases, {"c1": bad})
        self.assertLess(bad_report["pass_rate"], 1.0)
        self.assertLess(bad_report["evidence_coverage_rate"], 1.0)
        self.assertLess(bad_report["decomposition_coverage_rate"], 1.0)
        self.assertLess(bad_report["plan_valid_rate"], 1.0)
        self.assertLess(bad_report["tool_arg_success_rate"], 1.0)
        gate = gate_report(bad_report)
        self.assertFalse(gate["ok"])
        self.assertTrue(gate["violations"])

        forbidden = dict(good, actions=["locate_build", "read_log", "group_log"])
        f_report = evaluate(cases, {"c1": forbidden})
        self.assertEqual(f_report["forbidden_rate"], 1.0)
        self.assertFalse(gate_report(f_report)["ok"])

    def test_fail_closed_edges(self) -> None:
        from evals.task_eval import evaluate, gate_report, _ratio

        base_case = {
            "id": "c1", "required_actions": ["a"], "forbidden_actions": ["bad"],
            "evidence_required": ["e"], "expected_terminal": "SUCCESS",
            "sub_questions": ["s"], "plan": [{"tool": "t"}],
            "required_plan_steps": 1,
        }
        base_rec = {
            "id": "c1", "actions": ["a"], "evidence": ["e"],
            "terminal": "SUCCESS", "covered_sub_questions": ["s"],
            "plan_steps": [{"tool": "t", "valid": True}],
            "tool_calls": [{"tool": "t", "args_ok": True}],
            "recovered_failures": 0, "failed_calls": 0,
            "latency_ms": 100, "tokens": 100,
        }
        # 缺 latency/tokens 不能被当 0 空过上限门禁
        missing = dict(base_rec)
        missing.pop("latency_ms")
        missing.pop("tokens")
        r = evaluate([base_case], {"c1": missing})
        self.assertGreater(r["telemetry_missing"], 0)
        self.assertFalse(gate_report(r)["ok"])
        self.assertLess(r["pass_rate"], 1.0)

        # 编造多一条子问题 / 参数失败均不得通过单任务
        extra = dict(base_rec, covered_sub_questions=["s", "new"])
        self.assertLess(evaluate([base_case], {"c1": extra})["pass_rate"], 1.0)
        bad_args = dict(base_rec, tool_calls=[{"tool": "t", "args_ok": False}],
                        failed_calls=1, recovered_failures=1)
        self.assertLess(evaluate([base_case], {"c1": bad_args})["pass_rate"], 1.0)
        # 有失败未恢复：任务不得通过
        unrecovered = dict(base_rec, tool_calls=[
            {"tool": "t", "args_ok": True, "failed": True},
            {"tool": "t", "args_ok": True},
        ], failed_calls=1, recovered_failures=0)
        self.assertLess(evaluate([base_case], {"c1": unrecovered})["pass_rate"], 1.0)

        # 伪造恢复自报与坏类型不崩溃且判无效
        fake = dict(base_rec, recovered_failures=999, failed_calls=0)
        fr = evaluate([base_case], {"c1": fake})
        self.assertEqual(fr["recovery_rate"], 0.0)
        self.assertGreater(fr["invalid_records"], 0)
        self.assertFalse(gate_report(fr)["ok"])
        bad_types = dict(base_rec, latency_ms="fast", tokens="many",
                         failed_calls="x", recovered_failures="y",
                         tool_calls="oops")
        br = evaluate([base_case], {"c1": bad_types})
        self.assertGreater(br["invalid_records"], 0)
        self.assertFalse(gate_report(br)["ok"])

        # 空用例集不得空门禁通过
        empty = evaluate([], {})
        self.assertEqual(empty["pass_rate"], 0.0)
        self.assertFalse(gate_report(empty)["ok"])
        # 未舍入比较：0.94996 不应被当作 >= 0.95
        fake_report = {"total": 1, "pass_rate": 0.94996}
        self.assertFalse(gate_report(fake_report, {"pass_rate_min": 0.95})["ok"])
        # 自定义 thresholds 缺键不得 KeyError
        self.assertIsInstance(gate_report({"total": 1, "pass_rate": 1.0},
                                          {"pass_rate_min": 0.5}), dict)
        self.assertAlmostEqual(_ratio(0, 0, 0.0), 0.0)

    def test_runner_task_commands_and_fixtures(self) -> None:
        from evals import run_answer_evals

        self.assertEqual(run_answer_evals.main(["task-selftest"]), 0)
        fixture = ROOT / "evals" / "fixtures" / "answers_20261208.jsonl"
        self.assertTrue(fixture.exists(), "文档引用的答案夹具必须真实存在")
        task_fixture = ROOT / "evals" / "fixtures" / "task_records_synthetic.jsonl"
        self.assertTrue(task_fixture.exists(), "任务评分夹具必须存在")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "task_report.json"
            code = run_answer_evals.main([
                "task-score", "--records", str(task_fixture), "--out", str(out),
            ])
            self.assertEqual(code, 0)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("pass_rate", report)
            self.assertIn("gate", report)
            # 门禁失败必须返回非零
            bad = Path(td) / "bad_records.jsonl"
            bad.write_text(json.dumps({"id": "build-01", "actions": [],
                                       "evidence": [], "terminal": "FAILED"},
                                      ensure_ascii=False) + "\n",
                           encoding="utf-8")
            self.assertEqual(run_answer_evals.main([
                "task-score", "--records", str(bad)]), 2)


if __name__ == "__main__":
    unittest.main()
