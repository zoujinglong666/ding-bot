# -*- coding: utf-8 -*-
"""把黄金集接入 pytest：每次改动都跑一遍确定性安全层回归。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals"))

import run_evals  # noqa: E402


def test_golden_cases():
    cases = run_evals.load_cases()
    assert cases, "黄金集为空"
    failures = {c["id"]: run_evals.check_case(c) for c in cases}
    failures = {k: v for k, v in failures.items() if v}
    assert not failures, failures
