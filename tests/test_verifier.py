# -*- coding: utf-8 -*-
"""通用证据校验：编号、提交、证据引用必须能在工具结果里找到。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_core.verifier import redact_unsupported, verify_answer_evidence  # noqa: E402

OBS = [{"tool": "jenkins_log", "result": "构建 #142 失败，提交 a1b2c3d4，证据 E1"}]


def test_supported_claims_pass():
    answer = "构建 #142 失败（提交 a1b2c3d4，证据 E1）"
    assert verify_answer_evidence(answer, OBS) == []


def test_unsupported_build_and_evidence_are_flagged():
    answer = "构建 #999 失败（证据 E9，提交 deadbeef）"
    violations = verify_answer_evidence(answer, OBS)
    assert any("#999" in v for v in violations)
    assert any("E9" in v for v in violations)
    assert any("deadbeef" in v for v in violations)
    redacted = redact_unsupported(answer, violations)
    assert "#999" not in redacted and "E9" not in redacted and "deadbeef" not in redacted
    assert "已隐去" in redacted


def test_pure_numeric_date_is_not_commit_hash():
    answer = "构建 #142 发生在 20261203"
    assert verify_answer_evidence(answer, OBS) == []
