# -*- coding: utf-8 -*-
"""本地编码智能体 CLI 适配器（Trae Agent / CodeBuddy 等同款）。

安全约束：原仓库绝不改动。CLI 在隔离工作区里执行：
- 原仓库是 git 仓库 → `git worktree add --detach`，结束后 `worktree remove --force`；
- 否则复制目录并临时 `git init` + 基线 commit，结束后整体删除。

CLI 命令从 .env 的 `CODING_AGENT_CMD_JSON`（推荐 JSON 数组）或
`CODING_AGENT_CMD` / 兼容旧名 `CODEBUDDY_CMD` 读取，支持占位符：
`{question}` / `{repo}` / `{workdir}` / `{url}` / `{bug_id}` /
`{prompt_file}` / `{patch_file}`。

Trae Agent 实测可用命令（需本机安装 trae-cli 并配好模型 key）：

    ["trae-cli","run","--file","{prompt_file}","--working-dir","{workdir}",
     "--must-patch","--patch-path","{patch_file}"]
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import tempfile

DEFAULT_CMD = 'trae-cli run --file "{prompt_file}" --working-dir "{workdir}" --must-patch --patch-path "{patch_file}"'
# Trae Agent 预设：用 --file 传中文 prompt，--patch-path 拿 diff，--working-dir 指向隔离工作区
TRAE_ARGV = ["{bin}", "run", "--file", "{prompt_file}",
             "--working-dir", "{workdir}", "--provider", "{provider}",
             "--model", "{model}", "--config-file", "{config_file}",
             "--must-patch", "--patch-path", "{patch_file}"]


def build_prompt(bug: dict, repo: str, extra: str = "") -> str:
    import zentao_tools

    parts = [
        "请根据下面的禅道 bug 修改代码。只允许在隔离工作区里改动；"
        "最终必须给出 unified diff 补丁，不要提交、不要推送。",
        f"原仓库路径（仅用于说明，不要直接改）：{repo}",
        f"Bug：{zentao_tools.summarize(bug, limit=8000)}",
    ]
    if str(extra or "").strip():
        parts.append(f"补充要求（人工给出）：{str(extra).strip()[:2000]}")
    parts.append(
        "如果缺少文件路径、模块位置或复现环境，先列出需要人工确认的问题，不要猜测；"
        "先实现修复，再给出 diff。")
    return "\n\n".join(parts)


def _argv(cmd_template: str, values: dict) -> list[str]:
    raw = os.getenv("CODING_AGENT_CMD_JSON", "").strip() or os.getenv(
        "CODEBUDDY_CMD_JSON", "").strip()
    if raw:
        items = json.loads(raw)
        if not isinstance(items, list) or not items:
            raise ValueError("CODING_AGENT_CMD_JSON 必须是非空 JSON 数组")
        return [str(x).format(**values) for x in items]
    preset = os.getenv("CODING_AGENT", "").strip().lower()
    if preset in ("trae", "trae-agent", "trae_agent"):
        return [x.format(**values) for x in TRAE_ARGV]
    filled = cmd_template.format(**values)
    # Windows 路径含反斜杠，posix=False 更接近 cmd 的引号语义
    return shlex.split(filled, posix=(os.name != "nt"))


def _write_trae_config(path: str) -> None:
    """在隔离工作区里生成 trae_config.yaml；密钥只落临时目录，随工作区一起删。"""
    import json as _json
    key = os.getenv("OPENAI_API_KEY", "") or os.getenv("LLM_API_KEY", "")
    base_url = os.getenv("OPENAI_BASE_URL", "") or os.getenv("LLM_BASE_URL", "")
    model = os.getenv("CODING_AGENT_MODEL", "") or os.getenv("LLM_MODEL", "")
    text = f"""agents:
  trae_agent:
    enable_lakeview: false
    model: trae_agent_model
    max_steps: 30
    tools: [bash, str_replace_based_edit_tool, sequentialthinking, task_done]
model_providers:
  openai:
    api_key: {_json.dumps(key)}
    provider: openai
    base_url: {_json.dumps(base_url)}
models:
  trae_agent_model:
    model_provider: openai
    model: {_json.dumps(model)}
    max_tokens: 4096
    temperature: 0.3
    top_p: 1
    top_k: 0
    max_retries: 3
    parallel_tool_calls: true
"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _git(args: list[str], cwd: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def prepare_workspace(repo: str) -> tuple[str, str, object]:
    """返回 (隔离工作目录, 补丁路径, 清理函数)，绝不返回原仓库路径作为工作目录。"""
    base = tempfile.mkdtemp(prefix="coding_agent_ws_")
    workdir = os.path.join(base, "repo")
    patch_path = os.path.join(base, "patch.diff")

    def cleanup() -> None:
        if os.path.isdir(os.path.join(repo, ".git")) and os.path.isdir(workdir):
            with __import__("contextlib").suppress(Exception):
                _git(["worktree", "remove", "--force", workdir], cwd=repo)
        shutil.rmtree(base, ignore_errors=True)

    try:
        if os.path.isdir(os.path.join(repo, ".git")):
            _git(["worktree", "add", "--detach", workdir, "HEAD"], cwd=repo)
        else:
            shutil.copytree(repo, workdir, ignore=shutil.ignore_patterns(".git"))
            _git(["init", "-q"], cwd=workdir)
            _git(["add", "-A"], cwd=workdir)
            _git(["-c", "user.email=agent@local", "-c", "user.name=agent",
                  "commit", "-qm", "baseline"], cwd=workdir)
    except Exception:
        cleanup()
        raise
    return workdir, patch_path, cleanup


async def _diff_from_workspace(workdir: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", "--no-pager", "diff", cwd=workdir,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    return out.decode("utf-8", "replace")


async def generate_patch(bug: dict, repo: str, extra: str = "") -> str:
    repo = str(repo or "").strip()
    if not repo or not os.path.isdir(repo):
        return ("未执行：仓库路径无效或不存在。请回复「确认 <仓库绝对路径>」，"
                "例如「确认 D:\\workCode\\super-ai\\dingtalk-ai-bot」。")
    try:
        workdir, patch_path, cleanup = prepare_workspace(repo)
    except Exception as e:
        return f"未执行：隔离工作区创建失败（{type(e).__name__}: {e}）。"

    cmd_template = (os.getenv("CODING_AGENT_CMD", "").strip()
                    or os.getenv("CODEBUDDY_CMD", "").strip() or DEFAULT_CMD)
    question = build_prompt(bug, repo, extra)
    preset = os.getenv("CODING_AGENT", "").strip().lower()
    values = {
        "question": question, "repo": repo, "workdir": workdir,
        "url": str(bug.get("url") or ""), "bug_id": str(bug.get("id") or ""),
        "prompt_file": "", "patch_file": patch_path,
        "bin": os.getenv("CODING_AGENT_BIN", "").strip() or "trae-cli",
        "provider": os.getenv("CODING_AGENT_PROVIDER", "").strip() or "openai",
        "model": os.getenv("CODING_AGENT_MODEL", "").strip()
                 or os.getenv("LLM_MODEL", "").strip(),
        "config_file": os.path.join(os.path.dirname(patch_path), "trae_config.yaml"),
    }
    if preset in ("trae", "trae-agent", "trae_agent"):
        _write_trae_config(values["config_file"])
    if (preset in ("trae", "trae-agent", "trae_agent")
            or "{prompt_file}" in cmd_template or "{prompt_file}" in (
                os.getenv("CODING_AGENT_CMD_JSON", "") + os.getenv("CODEBUDDY_CMD_JSON", ""))):
        fd, values["prompt_file"] = tempfile.mkstemp(
            prefix="coding_agent_prompt_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(question)
    try:
        argv = _argv(cmd_template, values)
        if not argv:
            return "未执行：编码智能体命令为空。"
        timeout = int(os.getenv("CODING_AGENT_TIMEOUT", os.getenv("CODEBUDDY_TIMEOUT", "300")))
        child_env = os.environ.copy()
        # 复用主机器人已配好的模型（OpenAI 兼容端点），不要求用户另填一份密钥
        if child_env.get("LLM_API_KEY") and not child_env.get("OPENAI_API_KEY"):
            child_env["OPENAI_API_KEY"] = child_env["LLM_API_KEY"]
        if child_env.get("LLM_BASE_URL") and not child_env.get("OPENAI_BASE_URL"):
            child_env["OPENAI_BASE_URL"] = child_env["LLM_BASE_URL"]
        # trae-cli 内部用 Path.read_text() 读 prompt 文件；Windows 默认 GBK 会解不了 UTF-8 中文
        child_env["PYTHONUTF8"] = "1"
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=workdir, env=child_env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except FileNotFoundError:
            return ("未执行：找不到编码智能体 CLI。请在 .env 设置 "
                    "CODING_AGENT=trae 与 CODING_AGENT_BIN=<trae-cli 绝对路径>，"
                    "或设置 CODING_AGENT_CMD_JSON 为可执行命令。")
        except asyncio.TimeoutError:
            return f"未执行：编码智能体超过 {timeout}s 未完成。"
        if proc.returncode != 0:
            detail = err.decode("utf-8", "replace")[:2000]
            return f"编码智能体执行失败（exit={proc.returncode}）：{detail}"
        text = ""
        if os.path.exists(patch_path):
            with open(patch_path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()[:16000]
        if not text.strip():
            text = (await _diff_from_workspace(workdir))[:16000]
        if not text.strip():
            text = out.decode("utf-8", "replace")[:16000]
        return text or "编码智能体没有输出补丁。"
    except Exception as e:
        return f"未执行：编码智能体调用异常（{type(e).__name__}: {e}）。"
    finally:
        if values.get("prompt_file"):
            try:
                os.unlink(values["prompt_file"])
            except OSError:
                pass
        cleanup()
