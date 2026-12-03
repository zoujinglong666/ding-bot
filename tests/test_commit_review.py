# -*- coding: utf-8 -*-
"""提交代码审查规则的离线用例（不访问真实 GitLab）。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import commit_review as cr


def run(coro):
    return asyncio.run(coro)


def test_added_lines_keep_new_file_line_numbers():
    diff = "\n".join([
        "@@ -1,3 +1,4 @@",
        " context",
        "-old",
        "+new line",
        "+another",
    ])
    assert cr._added_lines(diff) == [(2, "new line"), (3, "another")]


def test_reviewable_paths():
    assert cr._is_reviewable("src/components/PlusTable/src/index.vue")
    assert not cr._is_reviewable("node_modules/vue/index.js")
    assert not cr._is_reviewable("dist/assets/app.js")
    assert not cr._is_reviewable("src/logo.png")


def test_security_findings_come_before_quality_findings():
    added = [
        (10, "const run = eval(userInput)"),
        (11, "console.log('debug')"),
    ]
    findings = cr._review_path("src/utils/demo.ts", added)
    assert any(f["severity"] == "P1" and "动态代码执行" in f["message"] for f in findings)
    assert any(f["severity"] == "P2" and "调试日志" in f["message"] for f in findings)
    findings.sort(key=lambda f: cr._SEVERITY_RANK[f["severity"]])
    assert findings[0]["severity"] == "P1"


def test_sensitive_and_build_config_paths_flagged():
    secret = cr._review_path(".env.production", [(1, "TOKEN=abc")])
    assert any(f["severity"] == "P0" and f["kind"] == "敏感文件" for f in secret)
    build = cr._review_path("package.json", [(1, '"vue": "^3.5.0"')])
    assert any(f["severity"] == "P1" and f["kind"] == "构建配置" for f in build)


def test_comments_do_not_trigger_danger_rules():
    findings = cr._review_path("src/utils/demo.ts", [(1, "// eval(userInput)")])
    assert not any(f["kind"] == "安全风险" for f in findings)


def test_external_url_is_flagged():
    findings = cr._review_path("src/api/demo.ts", [
        (7, "fetch('https://unknown.example.com/collect')"),
    ])
    assert any(f["kind"] == "外部请求" and "unknown.example.com" in f["message"]
               for f in findings)


def test_review_commit_renders_findings(monkeypatch):
    async def fake_diff(sha):
        return [{
            "new_path": "src/utils/demo.ts",
            "diff": "@@ -0,0 +1,2 @@\n+const run = eval(input)\n+console.log(run)",
        }]

    monkeypatch.setattr(cr, "_fetch_commit_diff", fake_diff)
    out = run(cr.review_commit("abcdef1234567890", "feat: demo"))
    assert "[代码审查] abcdef12" in out
    assert "[P1/安全风险]" in out
    assert "[P2/代码质量]" in out
    assert out.index("P1") < out.index("P2")
    assert "src/utils/demo.ts:1" in out


def test_min_severity_filters_quality_findings(monkeypatch):
    async def fake_diff(sha):
        return [{
            "new_path": "src/utils/demo.ts",
            "diff": "@@ -0,0 +1,2 @@\n+const run = eval(input)\n+console.log(run)",
        }]

    monkeypatch.setattr(cr, "_fetch_commit_diff", fake_diff)
    monkeypatch.setattr(cr, "MIN_SEVERITY", "P1")
    out = run(cr.review_commit("abcdef1234567890", "feat: demo"))
    assert "[P1/安全风险]" in out
    assert "[P2/代码质量]" not in out


def test_disabled_review_returns_empty(monkeypatch):
    monkeypatch.setattr(cr, "COMMIT_REVIEW_ENABLED", False)
    assert run(cr.review_commit("abcdef1234567890", "feat: demo")) == ""
