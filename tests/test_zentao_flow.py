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
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import codebuddy_tools  # noqa: E402
import zentao_flow  # noqa: E402
import zentao_tools  # noqa: E402

BUG = {"id": "7734", "url": "https://zentao.dev.ctonetech.net/bug-view-7734.html",
       "title": "登录页偶发 500", "fields": {"严重程度": "严重", "状态": "激活"},
       "raw_text": "打开登录页偶发 500，复现步骤：刷新三次。", "attachments": []}


class TestBudgetInvariant(unittest.TestCase):
    def test_handle_timeout_covers_cli_timeout(self) -> None:
        """看门狗必须大于编码智能体超时，否则直修任务会被 prematurely 掐断成孤儿。

        2026-12-16 事故：HANDLE_TIMEOUT=240 < CODING_AGENT_TIMEOUT=600，
        /修复#7746 跑满 240s 被强制释放，用户看不到任何回复。
        """
        code = (
            "import os;"
            "from dotenv import load_dotenv;"
            "load_dotenv(override=True);"
            "import reply_bot;"
            "print(reply_bot.HANDLE_TIMEOUT)"
        )
        env = os.environ.copy()
        env.pop("HANDLE_TIMEOUT", None)  # 用代码默认值，不受外部覆盖影响
        out = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        handle_timeout = int(out.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
        cli_timeout = int(os.getenv("CODING_AGENT_TIMEOUT", "600") or 600)
        self.assertGreater(
            handle_timeout, cli_timeout,
            f"HANDLE_TIMEOUT({handle_timeout}) 必须 > CODING_AGENT_TIMEOUT({cli_timeout})")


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

    def test_extract_bug_ref_from_number_command(self) -> None:
        """私聊发「修复#7746」这类命令时，能按编号构造 bug 链接（不误伤普通文本）。"""
        self.assertEqual(
            zentao_tools.extract_bug_ref("修复#7746 这个bug"),
            "https://zentao.dev.ctonetech.net/bug-view-7746.html")
        self.assertEqual(
            zentao_tools.extract_bug_ref("#7746"),
            "https://zentao.dev.ctonetech.net/bug-view-7746.html")
        self.assertEqual(zentao_tools.extract_bug_ref("修复一下这个 bug"), "")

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

    def test_start_with_default_repo_fixes_directly(self) -> None:
        """配了 ZENTAO_FIX_REPO：发链接直接出 diff，不留 pending。"""
        with patch.dict("os.environ", {"ZENTAO_FIX_REPO": "D:\\default-repo"}):
            with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
                with patch.object(codebuddy_tools, "generate_patch",
                                  AsyncMock(return_value="--- a/x.py\n+++ b/x.py")) as mock:
                    out = asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        self.assertIn("```diff", out)
        self.assertEqual(mock.await_args.args[1], "D:\\default-repo")
        # 直修不留 pending，后续任何「确认」都不应再触发
        self.assertIsNone(asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认 D:\\x")))

    def test_start_without_default_repo_still_asks_confirm(self) -> None:
        """未配 ZENTAO_FIX_REPO：保持原两步确认。"""
        with patch.dict("os.environ", {"ZENTAO_FIX_REPO": ""}):
            with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
                out = asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        self.assertIn("请人工确认", out)
        self.assertIn("确认 <仓库绝对路径>", out)

    def test_start_with_apply_enabled_asks_confirmation(self) -> None:
        """开启 ZENTAO_FIX_APPLY：生成 diff 后请求确认落盘，不直接写原仓库。"""
        with patch.dict("os.environ", {"ZENTAO_FIX_REPO": "D:\\repo",
                                       "ZENTAO_FIX_APPLY": "1"}):
            with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
                with patch.object(codebuddy_tools, "generate_patch",
                                  AsyncMock(return_value="--- a/x\n+++ b/x")):
                    with patch.object(codebuddy_tools, "apply_patch",
                                      Mock(return_value="已落盘")) as apply_mock:
                        out = asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
        self.assertIn("确认落盘", out)
        self.assertIn("D:\\repo", out)
        apply_mock.assert_not_called()

    def test_confirm_apply_applies_patch_and_clears_pending(self) -> None:
        """回复「确认落盘」后才 git apply，完成后清除 pending。"""
        with patch.dict("os.environ", {"ZENTAO_FIX_REPO": "D:\\repo",
                                       "ZENTAO_FIX_APPLY": "1"}):
            with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
                with patch.object(codebuddy_tools, "generate_patch",
                                  AsyncMock(return_value="--- a/x\n+++ b/x")):
                    asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
            with patch.object(codebuddy_tools, "apply_patch",
                              Mock(return_value="已落盘，未提交")) as apply_mock:
                out = asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认落盘"))
        self.assertIn("已落盘", out)
        apply_mock.assert_called_once()
        args = apply_mock.call_args.args
        self.assertEqual(args[0], "D:\\repo")
        self.assertIn("--- a/x", args[1])
        self.assertIsNone(asyncio.run(zentao_flow.continue_flow("cid", "oid", "确认落盘")))

    def test_cancel_clears_apply_pending(self) -> None:
        """取消待落盘状态时不应用补丁。"""
        with patch.dict("os.environ", {"ZENTAO_FIX_REPO": "D:\\repo",
                                       "ZENTAO_FIX_APPLY": "1"}):
            with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
                with patch.object(codebuddy_tools, "generate_patch",
                                  AsyncMock(return_value="patch")):
                    asyncio.run(zentao_flow.start("cid", "oid", BUG["url"]))
            with patch.object(codebuddy_tools, "apply_patch", Mock()) as apply_mock:
                out = asyncio.run(zentao_flow.continue_flow("cid", "oid", "取消"))
        self.assertIn("已取消", out)
        apply_mock.assert_not_called()

    def test_apply_patch_real_git(self) -> None:
        """真实 git apply：补丁落盘到当前工作区，不产生新 commit。"""
        with tempfile.TemporaryDirectory() as td:
            repo = os.path.join(td, "repo")
            os.makedirs(repo)
            target = os.path.join(repo, "x.py")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
            for args in (["init", "-q"], ["add", "-A"],
                         ["-c", "user.email=a@b", "-c", "user.name=a",
                          "commit", "-qm", "base"]):
                subprocess.run(["git", *args], cwd=repo, check=True)
            patch_text = ("diff --git a/x.py b/x.py\n"
                          "--- a/x.py\n+++ b/x.py\n"
                          "@@ -1 +1 @@\n-x = 1\n+x = 2\n")
            msg = codebuddy_tools.apply_patch(repo, patch_text)
            self.assertIn("已应用", msg)
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "x = 2\n")
            status = subprocess.run(["git", "status", "--short"], cwd=repo,
                                    stdout=subprocess.PIPE, check=True).stdout.decode()
            self.assertIn("M x.py", status)
            log = subprocess.run(["git", "log", "--oneline"], cwd=repo,
                                 stdout=subprocess.PIPE, check=True).stdout.decode()
            self.assertEqual(len(log.strip().splitlines()), 1)

    def test_apply_patch_check_failure_leaves_repo_untouched(self) -> None:
        """补丁上下文不匹配时 --check 失败，原仓库一个字节都不改。"""
        with tempfile.TemporaryDirectory() as td:
            repo = os.path.join(td, "repo")
            os.makedirs(repo)
            target = os.path.join(repo, "x.py")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
            for args in (["init", "-q"], ["add", "-A"],
                         ["-c", "user.email=a@b", "-c", "user.name=a",
                          "commit", "-qm", "base"]):
                subprocess.run(["git", *args], cwd=repo, check=True)
            patch_text = ("diff --git a/x.py b/x.py\n"
                          "--- a/x.py\n+++ b/x.py\n"
                          "@@ -1 +1 @@\n-y = 9\n+x = 2\n")
            msg = codebuddy_tools.apply_patch(repo, patch_text)
            self.assertIn("校验失败", msg)
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "x = 1\n")
            status = subprocess.run(["git", "status", "--short"], cwd=repo,
                                    stdout=subprocess.PIPE, check=True).stdout.decode()
            self.assertEqual(status.strip(), "")

    def test_new_bug_links_only_picks_new_bugs(self) -> None:
        """轮询触发的唯一新增判定：只挑本次新增且带链接的 bug，任务/旧 bug 不算。"""
        old = {"bug-1": "激活｜旧 bug", "task-9": "进行中｜旧任务"}
        new = dict(old)
        new.update({"bug-2": "激活｜新 bug", "task-10": "未开始｜新任务"})
        lists = {
            "bugs": [
                {"id": "1", "kind": "bug", "link": "https://x/bug-view-1.html"},
                {"id": "2", "kind": "bug", "link": "https://x/bug-view-2.html"},
            ],
            "tasks": [
                {"id": "10", "kind": "task", "link": "https://x/task-view-10.html"},
            ],
        }
        self.assertEqual(
            zentao_tools.new_bug_links(old, new, lists),
            ["https://x/bug-view-2.html"])

    def test_poll_triggered_pending_matches_real_chat_reply(self) -> None:
        """轮询触发时拿不到会话 id；用户从真实私聊回复仍能命中同一 pending。"""
        with patch.object(zentao_tools, "fetch_bug", AsyncMock(return_value=BUG)):
            first = asyncio.run(zentao_flow.start("", "owner-oid", BUG["url"]))
        self.assertIn("登录页偶发 500", first)
        with patch.object(codebuddy_tools, "generate_patch",
                          AsyncMock(return_value="--- a/x\n+++ b/x")):
            out = asyncio.run(zentao_flow.continue_flow(
                "real-cid", "owner-oid", "确认 D:\\repo"))
        self.assertIn("```diff", out)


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

    def test_default_preset_is_codebuddy_cli(self) -> None:
        """默认执行器是 CodeBuddy CLI 无头模式，不再依赖 trae-cli。"""
        with patch.dict("os.environ", {
                "CODING_AGENT": "", "CODING_AGENT_BIN": "",
                "CODING_AGENT_CMD_JSON": "", "CODEBUDDY_CMD_JSON": ""}, clear=False):
            argv = codebuddy_tools._argv("ignored", {
                "bin": "buddycn", "question": "请修 bug",
                "prompt_file": "", "workdir": "D:\\tmp\\repo",
                "patch_file": "D:\\tmp\\patch.diff", "repo": "D:\\repo",
                "url": BUG["url"], "bug_id": "7734",
                "provider": "openai", "model": "m",
                "config_file": "D:\\tmp\\trae_config.yaml"})
        self.assertEqual(argv[:4], ["buddycn", "--cli", "--", "-p"])
        self.assertIn("-y", argv)
        self.assertIn("请修 bug", argv)
        self.assertNotIn("--file", argv)
        self.assertNotIn("--must-patch", argv)
        self.assertNotIn("D:\\tmp\\patch.diff", argv)

    def test_codebuddy_preset_uses_custom_bin(self) -> None:
        with patch.dict("os.environ", {
                "CODING_AGENT": "codebuddy",
                "CODING_AGENT_BIN": "D:\\bin\\buddycn.exe",
                "CODING_AGENT_CMD_JSON": "", "CODEBUDDY_CMD_JSON": ""}, clear=False):
            argv = codebuddy_tools._argv("ignored", {
                "bin": "D:\\bin\\buddycn.exe", "question": "q",
                "prompt_file": "", "workdir": "D:\\tmp\\repo",
                "patch_file": "D:\\tmp\\patch.diff", "repo": "D:\\repo",
                "url": BUG["url"], "bug_id": "7734",
                "provider": "openai", "model": "m",
                "config_file": "D:\\tmp\\trae_config.yaml"})
        self.assertEqual(argv[0], "D:\\bin\\buddycn.exe")
        self.assertEqual(argv[1:4], ["--cli", "--", "-p"])
        self.assertIn("q", argv)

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

    def test_windows_cmd_shim_resolved_to_exe(self) -> None:
        """Windows 的 buddycn.cmd 不能被 create_subprocess_exec 直接执行，须解析成 exe+cli.js。"""
        self.assertTrue(hasattr(codebuddy_tools, "_resolve_cli_launch"))
        launch = codebuddy_tools._resolve_cli_launch("buddycn")
        if os.name == "nt" and launch:
            exe, cli, extra_env = launch
            self.assertTrue(exe.lower().endswith(".exe"), exe)
            self.assertTrue(cli.replace("\\", "/").endswith("/cli.js"), cli)
            self.assertEqual(extra_env.get("ELECTRON_RUN_AS_NODE"), "1")
        else:
            self.assertIsNone(launch)

    def test_codebuddy_style_cli_patch_comes_from_git_diff(self) -> None:
        """CodeBuddy CLI 不写 patch 文件：补丁取隔离工作区 git diff，原仓库不变。"""
        with tempfile.TemporaryDirectory() as td:
            repo = os.path.join(td, "repo")
            os.makedirs(repo)
            target = os.path.join(repo, "a.py")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
            for args in (
                ["init", "-q"],
                ["add", "-A"],
                ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base"],
            ):
                subprocess.run(["git", *args], cwd=repo, check=True)
            fake = os.path.join(td, "fake_buddycn.py")
            with open(fake, "w", encoding="utf-8") as fh:
                fh.write(
                    "import sys\n"
                    "assert sys.argv[1:5] == ['--cli', '--', '-p', '-y'], sys.argv\n"
                    "assert 'unified diff' in sys.argv[-1]\n"
                    "open('a.py', 'w', encoding='utf-8').write('x = 2\\n')\n"
                )
            cmd = json.dumps([sys.executable, fake, "--cli", "--", "-p", "-y",
                              "--output-format", "text", "{question}"])
            with patch.dict("os.environ", {"CODING_AGENT_CMD_JSON": cmd}):
                out = asyncio.run(codebuddy_tools.generate_patch(BUG, repo))
            self.assertIn("diff --git a/a.py", out)
            self.assertIn("+x = 2", out)
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "x = 1\n")


if __name__ == "__main__":
    unittest.main()
