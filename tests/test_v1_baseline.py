# -*- coding: utf-8 -*-
"""V1 基线：确定性安全层仍绿，标注案例可复现，发布门槛不被伪造。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals"))

import v1_baseline  # noqa: E402


def test_deterministic_baseline_has_no_failure():
    result = v1_baseline.deterministic_baseline()
    assert result["total"] >= 20
    assert result["failures"] == {}


def test_annotated_cases_replay_and_report_honest_coverage():
    cases = v1_baseline.load_annotated_cases()
    fixtures = v1_baseline.load_fixtures()
    assert len(cases) == 50
    for case in cases:
        if str(case.get("mode") or "flow") == "static":
            assert v1_baseline.check_static_case(case) == [], case["id"]
        else:
            replay = v1_baseline.replay_case(case, fixtures)
            assert v1_baseline.check_case(case, replay) == [], case["id"]
    report = v1_baseline.build_report()
    assert report["annotated"]["passed"] == 50
    assert report["annotated"]["ready_for_release_gate"] is True
    assert report["annotated"]["real_deidentified_cases"] == 0
    assert report["release_gate"]["met"] is False
    assert report["annotated"]["per_split"]["holdout"]["total"] >= 10
