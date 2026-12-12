# -*- coding: utf-8 -*-
"""回归：禅道 bug → CodeBuddy diff 的两步人工介入流程（不写文件、不提交）。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import codebuddy_tools  # noqa: E402
import zentao_flow  # noqa: E402
import zentao_tools  # noqa: E402

BUG = {"id": "7734", "url": "https://zentao.dev.ctonetech.net/bug-view-7734.html",
       "title": "登录页偶发 500", "fields": {"严重程度": "严重", "状态": "激活"},
       "raw_text": "打开登录页偶发 500，复现步骤：刷新三次。", "attachments": []}


class TestZentaoFlow(unittest.TestCase):
    def setUp(self) -> None:
        zentao_flow.clear()

    def tearDown(self) -> None:
        zentao_flow.clear()

    def test_extract_bug_url(self) -> None:
        self.assertEqual(
            zentao_tools.extract_bug_url(
                "看一下 https://zentao.dev.ctonetech.net/bug-view-7734.html 谢谢"),
            BUG["url"])

    def test_login_js_redirect_is_recognized(self) -> None:
        html = "<script>self.location='/bug-view-7734.html';</script>"
        self.assertEqual(zentao_tools.extract_redirect(html), "/bug-view-7734.html")

    def test_parse_real_bug_structure(self) -> None:
        html = ("<html><title>7734【备货单】缺少搜索条件 - 禅道</title>"
                "<table><tr><th>严重程度</th><td>严重</td></tr>"
                "<tr><th>状态</th><td>激活</td></tr></table></html>")
        parsed = zentao_tools.parse_bug_page(html, BUG["url"])
        self.assertIn("备货单", parsed["title"])
        self.assertEqual(parsed["fields"]["状态"], "激活")

    def test_start_and_confirm_without_path(self) -> None:
        with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
            first = asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        self.assertIn("登录页偶发 500", first)
        self.assertIn("确认", first)
        asked = asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认"))
        self.assertIn("缺仓库路径", asked)

    def test_confirm_generates_diff_only(self) -> None:
        with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
            asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        with patch.object(codebuddy_tools, "generate_patch",
                          AsyncMock(return_value="--- a/x.py\n+++ b/x.py")) as mock:
            out = asyncio.run(zentao_flow.continue_flow(
                "cid", "oid", "确认 D:\\workCode\\demo 只改登录接口"))
        self.assertIn("```diff", out)
        self.assertIn("+++ b/x.py", out)
        args = mock.await_args.args
        self.assertEqual(args[1], "D:\\workCode\\demo")
        self.assertIn("只改登录接口", args[2])
        # 完成后状态清除，重复确认不会再次调用 CodeBuddy
        self.assertIsNone(asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认 D:\\x")))
        self.assertEqual(mock.await_count, 1)

    def test_cancel_clears_pending(self) -> None:
        with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
            asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        self.assertIn("已取消", asyncio.run(zentao_flow.continue_flow("cid", "oid", "取消")))
        self.assertIsNone(asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认 D:\\x")))


class TestCodeBuddyAdapter(unittest.TestCase):
    def test_prompt_mentions_repo_and_no_write(self) -> None:
        prompt = codebuddy_tools.build_prompt(BUG, "D:\\repo", "补充：看 auth.py")
        self.assertIn("D:\\repo", prompt)
        self.assertIn("登录页偶发 500", prompt)
        self.assertIn("不要直接改", prompt)
        self.assertIn("最终必须给出 unified diff 补丁", prompt)
        self.assertIn("补充：看 auth.py", prompt)

    def test_cmd_json_template(self) -> None:
        with patch.dict("os.environ", {
                "CODEBUDDY_CMD_JSON": '["codebuddy","-p","{prompt_file}"]'}):
            argv = codebuddy_tools._argv("ignored", {
                "prompt_file": "D:\\tmp\\p.txt", "question": "q",
                "repo": "D:\\repo", "url": BUG["url"], "bug_id": "7734"})
        self.assertEqual(argv, ["codebuddy", "-p", "D:\\tmp\\p.txt"])

    def test_preset_trae_cmd(self) -> None:
        with patch.dict("os.environ", {
                "CODING_AGENT": "trae",
                "CODING_AGENT_BIN": "D:\\venv\\Scripts\\trae-cli.exe"}, clear=False):
            # 清掉高级覆盖，确保走预设
            with patch.dict("os.environ", {
                    "CODING_AGENT_CMD_JSON": "", "CODEBUDDY_CMD_JSON": ""}):
                argv = codebuddy_tools._argv("ignored", {
                    "bin": "D:\\venv\\Scripts\\trae-cli.exe",
                    "prompt_file": "D:\\tmp\\p.txt", "workdir": "D:\\tmp\\repo",
                    "patch_file": "D:\\tmp\\patch.diff", "question": "q",
                    "repo": "D:\\repo", "url": BUG["url"], "bug_id": "7734",
                    "provider": "openai", "model": "m", "config_file": "D:\\tmp\\trae_config.yaml"})
        self.assertEqual(argv[:2], ["D:\\venv\\Scripts\\trae-cli.exe", "run"])
        self.assertIn("--must-patch", argv)
        self.assertIn("D:\\tmp\\patch.diff", argv)
        self.assertIn("D:\\tmp\\trae_config.yaml", argv)

    def test_trae_config_written_with_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "trae_config.yaml")
            with patch.dict("os.environ", {
                    "CODING_AGENT_MODEL": "test-model",
                    "LLM_API_KEY": "sk-secret", "LLM_BASE_URL": "https://x/v1"}):
                codebuddy_tools._write_trae_config(path)
            text = Path(path).read_text(encoding="utf-8")
            self.assertIn("test-model", text)
            self.assertIn("https://x/v1", text)
            self.assertIn("parallel_tool_calls: true", text)

    def test_isolated_workspace_keeps_original_untouched(self) -> None:
        """Trae 这类 CLI 会改工作区，必须在 worktree 隔离里跑。"""
        with tempfile.TemporaryDirectory() as td:
            repo = os.path.join(td, "repo")
            os.makedirs(repo)
            target = os.path.join(repo, "a.py")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a",
                            "commit", "-qm", "base"], cwd=repo, check=True)
            fake_cli = os.path.join(td, "fake_cli.py")
            with open(fake_cli, "w", encoding="utf-8") as fh:
                fh.write("import sys\n"
                         "open(sys.argv[1],'w').write('diff --git a/a.py b/a.py\\n+x = 2\\n')\n")
            cmd = json.dumps([sys.executable, fake_cli, "{patch_file}"])
            with patch.dict("os.environ", {"CODING_AGENT_CMD_JSON": cmd}):
                out = asyncio.run(codebuddy_tools.generate_patch(BUG, repo))
            self.assertIn("diff --git a/a.py", out)
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "x = 1\n")
            worktrees = subprocess.run(
                ["git", "worktree", "list"], cwd=repo,
                stdout=subprocess.PIPE, check=True).stdout.decode()
            self.assertEqual(worktrees.count("repo"), 1)


if __name__ == "__main__":
    unittest.main()
