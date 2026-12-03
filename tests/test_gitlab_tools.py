# -*- coding: utf-8 -*-
"""GitLab 代码检索工具 + 公共组件问答意图的离线用例（不访问真实 GitLab）。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import agent_intent as ai
import gitlab_tools as gt
import reply_bot as rb
import tool_evidence as te
from agent_intent import ALLOWED_INTENTS, INTENT_TOOLS


def run(coro):
    return asyncio.run(coro)


def test_clean_path_rejects_absolute_and_traversal():
    assert gt._clean_path("src/components/PlusTable") == "src/components/PlusTable"
    assert gt._clean_path("/src/components/", "") == "src/components"
    assert gt._clean_path("../etc/passwd") is None
    assert gt._clean_path("src/../../secret") is None
    assert gt._clean_path("src/components;rm") is None
    assert gt._clean_path(None, "src/components") == "src/components"


def test_path_allowlist_blocks_secrets_and_build_output():
    assert gt._is_path_allowed("src/components/PlusTable/src/index.vue")
    assert gt._is_path_allowed("docs/guide.md")
    assert not gt._is_path_allowed(".env")
    assert not gt._is_path_allowed("src/.env.local")
    assert not gt._is_path_allowed("src/config/id_rsa.pem")
    assert not gt._is_path_allowed("node_modules/vue/index.js")
    assert not gt._is_path_allowed("dist/assets/app.js")
    assert not gt._is_path_allowed("")


def test_path_allowlist_enforced_by_tools(monkeypatch):
    called = []

    async def fake_api(*args, **kwargs):
        called.append(args)
        return [], ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    assert "不在允许范围" in run(gt._tool_gitlab_tree({"path": ".env"}, {}))
    assert "不在允许范围" in run(gt._tool_gitlab_read_file({"path": ".env"}, {}))
    assert "不在允许范围" in run(gt._tool_gitlab_search_code({"query": "token", "path": ".env"}, {}))
    assert called == []


def test_gitlab_tree_formats_directories_and_files(monkeypatch):
    seen = {}

    async def fake_api(suffix, params, raw=False):
        seen.update(suffix=suffix, params=params)
        return [
            {"type": "tree", "path": "src/components/PlusTable"},
            {"type": "blob", "path": "src/components/PlusTable/index.ts"},
        ], ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    out = run(gt._tool_gitlab_tree({"path": "src/components", "recursive": "0"}, {}))
    assert seen["suffix"] == "/repository/tree"
    assert seen["params"]["recursive"] == "false"
    assert "[目录] src/components/PlusTable/" in out
    assert "[文件] src/components/PlusTable/index.ts" in out
    assert "GitLab test 分支目录" in out


def test_gitlab_read_file_numbers_and_truncates(monkeypatch):
    async def fake_api(suffix, params, raw=False):
        assert suffix.endswith("%2Findex.ts/raw")
        assert raw is True
        return "\n".join(f"line{i}" for i in range(1, 12)), ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    out = run(gt._tool_gitlab_read_file(
        {"path": "src/components/PlusTable/index.ts", "max_lines": "3"}, {}))
    assert "1 | line1" in out and "3 | line3" in out
    assert "仅展示前 3 行" in out
    assert "4 | line4" not in out


def test_gitlab_read_file_keyword_extracts_context_with_original_line_numbers(monkeypatch):
    source = "\n".join(f"line{i}" if i != 18 else "  pageSize: 10," for i in range(1, 31))

    async def fake_api(suffix, params, raw=False):
        return source, ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    out = run(gt._tool_gitlab_read_file({
        "path": "src/components/PlusTable/src/index.vue",
        "keyword": "pagesize", "context_lines": "2", "max_lines": "20",
    }, {}))
    assert "按关键字「pagesize」命中 1 处" in out
    assert "18 |   pageSize: 10," in out
    assert "16 | line16" in out and "20 | line20" in out
    assert "1 | line1" not in out  # 不再只读前 N 行
    assert "31 |" not in out


def test_gitlab_read_file_keyword_miss(monkeypatch):
    async def fake_api(suffix, params, raw=False):
        return "line1\nline2\nline3", ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    out = run(gt._tool_gitlab_read_file({
        "path": "src/components/PlusTable/src/index.vue", "keyword": "not-here",
    }, {}))
    assert out.startswith("未找到")


def test_gitlab_search_code_formats_paths_and_snippet(monkeypatch):
    async def fake_api(suffix, params, raw=False):
        assert suffix == "/search"
        assert params["scope"] == "blobs"
        assert params["search"] == "PlusTable"
        assert params["path"] == "src"  # 默认限定 src/，避免扫到密钥文件
        return [{
            "path": "src/components/PlusTable/src/index.vue",
            "startline": 42,
            "data": "export default defineComponent({\n  name: 'PlusTable',\n})",
        }], ""

    monkeypatch.setattr(gt, "_api_get", fake_api)
    out = run(gt._tool_gitlab_search_code({"query": "PlusTable"}, {}))
    assert "src/components/PlusTable/src/index.vue:42" in out
    assert "42 | export default defineComponent({" in out
    assert "/-/blob/test/" in out and "#L42" in out


def test_observations_block_keeps_full_gitlab_source_evidence():
    marker = " 11 |   pageNo: 1,\n 12 |   pageSize: 10"
    raw = ("【结构化工具结果】\n工具: gitlab_read_file\n来源: GitLab 源码文件\n"
           + "x" * 3000 + marker + "y" * 3000)
    text = te._observations_block({}, [{
        "step": 1, "tool": "gitlab_read_file", "args": {"path": "src/components/PlusTable/constants/page.ts"},
        "purpose": "读分页常量", "result": raw, "structured": {}, "evidence_id": "E1",
    }])
    assert marker in text
    assert "来源: GitLab 源码文件" in text
    assert "中间已裁剪" not in text


def test_code_qa_intent_and_tools_registered():
    # 语义由模型裁决，规则层不再靠组件名正则猜 code_qa
    normalized = ai._normalize_intent_result(
        {"intent": "code_qa", "slots": {"component": "PlusTable"}},
        {"intent": "general", "slots": {}}, "PlusTable 组件怎么用")
    assert normalized["intent"] == "code_qa"
    assert normalized["slots"]["component"] == "PlusTable"
    assert "code_qa" in ALLOWED_INTENTS
    for name in ("gitlab_tree", "gitlab_read_file", "gitlab_search_code"):
        assert name in rb.TOOL_REGISTRY
        assert name in INTENT_TOOLS["code_qa"]
    assert rb.TOOL_REGISTRY["gitlab_read_file"]["params"]["path"]["required"] is True
    assert "keyword" in rb.TOOL_REGISTRY["gitlab_read_file"]["params"]
    assert "context_lines" in rb.TOOL_REGISTRY["gitlab_read_file"]["params"]
