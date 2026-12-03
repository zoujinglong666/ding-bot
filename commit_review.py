# -*- coding: utf-8 -*-
"""GitLab 新提交自动审查：先安全/投毒风险，后代码质量提示。

纯确定性规则扫描，不阻断提交；结果由 pipeline_service 合并进提交播报消息。
"""
import os
import re
import urllib.parse

import aiohttp
from dotenv import load_dotenv

load_dotenv()

GITLAB_BASE_URL = os.getenv("GITLAB_BASE_URL", "https://gitlab.dev.ctonetech.net").rstrip("/")
GITLAB_TOKEN = os.getenv("GITLAB_TOKEN", "").strip()
GITLAB_PROJECT = os.getenv("GITLAB_PROJECT", "ctmy_erp/ctmy_erp_vue").strip().strip("/")
GITLAB_BRANCH = os.getenv("GITLAB_BRANCH", "test").strip()
GITLAB_VERIFY = os.getenv("GITLAB_VERIFY", "1") != "0"

COMMIT_REVIEW_ENABLED = os.getenv("COMMIT_REVIEW_ENABLED", "1") != "0"
MIN_SEVERITY = os.getenv("COMMIT_REVIEW_MIN_SEVERITY", "P2").strip().upper()
if MIN_SEVERITY not in ("P0", "P1", "P2"):
    MIN_SEVERITY = "P2"
MAX_FILES = max(1, min(int(os.getenv("COMMIT_REVIEW_MAX_FILES", "20") or 20), 100))
MAX_DIFF_CHARS = max(1000, int(os.getenv("COMMIT_REVIEW_MAX_DIFF_CHARS", "24000") or 24000))
MAX_FINDINGS = max(1, min(int(os.getenv("COMMIT_REVIEW_MAX_FINDINGS", "5") or 5), 20))

_SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2}
_API_TIMEOUT = 30

_SKIP_PATH_PARTS = ("node_modules/", "dist/", "build/", "coverage/", ".git/")
_SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
             ".woff", ".woff2", ".ttf", ".eot", ".pdf", ".zip", ".gz", ".tar", ".map")
_SECRET_PATH_RE = re.compile(
    r"(^|/)\.env|\.pem$|\.key$|\.p12$|\.pfx$|id_rsa|(^|/)(secrets?|credentials?)(/|$)", re.I)
_BUILD_CONFIG_RE = re.compile(
    r"(^|/)(\.gitlab-ci\.yml|\.github/workflows/|Dockerfile|docker-compose\.ya?ml|"
    r"nginx\.conf|vite\.config\.|webpack\.config\.|package\.json|pnpm-lock\.yaml|"
    r"yarn\.lock|package-lock\.json)", re.I)
_CODE_EXT = (".ts", ".tsx", ".js", ".jsx", ".vue", ".mjs", ".cjs")
_COMMENT_RE = re.compile(r"^\s*(?://|/\*|\*|#)")

# (severity, regex, message, suggestion)
_DANGER_RULES = (
    ("P1", r"\beval\s*\(", "新增动态代码执行", "改为静态映射或白名单，禁止执行不可信字符串"),
    ("P1", r"\bnew\s+Function\s*\(", "新增 Function 动态构造", "改为静态实现，避免动态生成函数"),
    ("P1", r"require\s*\(\s*['\"]child_process['\"]\s*\)|from\s+['\"]child_process['\"]",
     "引入子进程能力", "确认是否必要；避免在业务前端/服务端执行外部命令"),
    ("P1", r"\b(execSync|exec|spawn|spawnSync)\s*\(", "新增命令执行调用", "改为受控 API，禁止拼接外部输入"),
    ("P1", r"\bshell\s*:\s*true\b", "启用 shell 执行", "移除 shell=true，使用参数数组避免注入"),
    ("P1", r"\batob\s*\(", "新增 Base64 解码", "确认解码内容来源可信，禁止解码后执行"),
    ("P1", r"['\"][A-Za-z0-9+/=]{80,}['\"]", "疑似混淆长字符串", "确认是否嵌入加密/混淆载荷，建议改为可读常量"),
    ("P1", r"\brequire\s*\(\s*[^'\"`]", "动态 require", "改为静态 import，避免按外部输入加载模块"),
    ("P1", r"\bimport\s*\(\s*[^'\"`]", "动态 import", "改为静态 import 或限制在白名单路径"),
)
_QUALITY_RULES = (
    ("P2", r"\bconsole\.(log|debug|info)\s*\(", "遗留调试日志", "提交前移除或用统一 logger 控制"),
    ("P2", r"\bdebugger\b", "遗留 debugger", "提交前删除"),
    ("P2", r"\b(TODO|FIXME|HACK|XXX)\b", "遗留任务标记", "补充处理计划或建待办后再提交"),
    ("P2", r":\s*any\b|\bas\s+any\b", "使用 any 类型", "补充具体类型，避免类型检查失效"),
)
_URL_RE = re.compile(r"https?://[^\s'\"`)]+", re.I)


def _is_reviewable(path: str) -> bool:
    p = str(path or "").strip().replace("\\", "/")
    lower = p.lower()
    if not p or any(part in lower for part in _SKIP_PATH_PARTS):
        return False
    return not lower.endswith(_SKIP_EXT)


def _is_code_file(path: str) -> bool:
    return str(path or "").lower().endswith(_CODE_EXT)


def _added_lines(diff: str) -> list[tuple[int, str]]:
    """从 unified diff 提取新增行及其新文件行号。"""
    out: list[tuple[int, str]] = []
    new_line = 1
    in_hunk = False
    for raw in str(diff or "").splitlines():
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            new_line = int(m.group(1)) if m else 1
            in_hunk = True
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            out.append((new_line, raw[1:]))
            new_line += 1
        elif raw.startswith("-"):
            continue
        elif raw.startswith(" ") and in_hunk:
            new_line += 1
        elif raw.startswith("\\"):
            continue
    return out


def _finding(severity: str, kind: str, path: str, line: int,
             message: str, suggestion: str, evidence: str = "") -> dict:
    clean = re.sub(r"\s+", " ", str(evidence or "")).strip()[:120]
    return {"severity": severity, "kind": kind, "path": path, "line": max(1, int(line)),
            "message": message, "suggestion": suggestion, "evidence": clean}


def _review_path(path: str, added: list[tuple[int, str]]) -> list[dict]:
    findings: list[dict] = []
    lower = str(path or "").lower()
    if _SECRET_PATH_RE.search(lower):
        findings.append(_finding("P0", "敏感文件", path, 1,
                                 "提交涉及密钥/环境配置文件", "确认未写入真实凭据，并立即轮换可能泄露的值"))
    if _BUILD_CONFIG_RE.search(lower):
        findings.append(_finding("P1", "构建配置", path, 1,
                                 "提交修改依赖或构建/CI 配置", "重点核对依赖来源与脚本变更，确认无新增外部执行入口"))
    code_file = _is_code_file(lower)
    for line_no, content in added:
        text = str(content or "").rstrip("\r")
        comment = bool(_COMMENT_RE.match(text))
        if not comment:
            for severity, pattern, message, suggestion in _DANGER_RULES:
                if re.search(pattern, text, re.I):
                    findings.append(_finding(severity, "安全风险", path, line_no,
                                             message, suggestion, text.strip()))
        if code_file:
            for severity, pattern, message, suggestion in _QUALITY_RULES:
                if re.search(pattern, text, re.I):
                    findings.append(_finding(severity, "代码质量", path, line_no,
                                             message, suggestion, text.strip()))
        if len(text) > 200:
            findings.append(_finding("P2", "代码质量", path, line_no,
                                     "单行超过 200 字符", "拆分表达式或抽取常量，提升可读性", text[:80]))
        if not comment:
            for url in _URL_RE.findall(text):
                host = re.sub(r"^https?://", "", url, flags=re.I).split("/")[0].lower()
                if host.startswith(("localhost", "127.0.0.1", "0.0.0.0")):
                    continue
                findings.append(_finding("P2", "外部请求", path, line_no,
                                         f"新增外部地址 {host}", "确认域名在允许清单内且不会接收敏感数据", url))
    if len(added) > 300:
        findings.append(_finding("P2", "改动规模", path, 1,
                                 f"单文件新增 {len(added)} 行", "建议拆分提交，便于评审与回滚"))
    return findings


def _dedupe(findings: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for f in findings:
        key = (f["severity"], f["kind"], f["path"], f["line"], f["message"])
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def _render(sha: str, title: str, findings: list[dict]) -> str:
    short = str(sha or "")[:8]
    clean_title = re.sub(r"\s+", " ", str(title or "")).strip()[:60]
    lines = [f"[代码审查] {short} {clean_title}".rstrip(),
             "以下为自动规则扫描提示，仅作参考，不阻断提交："]
    for f in findings:
        ev = f"（证据：{f['evidence']}）" if f.get("evidence") else ""
        lines.append(f"- [{f['severity']}/{f['kind']}] {f['path']}:{f['line']} "
                     f"{f['message']}；建议：{f['suggestion']}{ev}")
    return "\n".join(lines)


async def _fetch_commit_diff(sha: str) -> list[dict] | None:
    if not GITLAB_TOKEN or not sha:
        return None
    url = (f"{GITLAB_BASE_URL}/api/v4/projects/"
           f"{urllib.parse.quote(GITLAB_PROJECT, safe='')}/repository/commits/"
           f"{urllib.parse.quote(sha, safe='')}/diff")
    timeout = aiohttp.ClientTimeout(total=_API_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                    url, headers={"PRIVATE-TOKEN": GITLAB_TOKEN},
                    ssl=GITLAB_VERIFY) as resp:
                if resp.status != 200:
                    print(f"[REVIEW] diff HTTP {resp.status}: {(await resp.text())[:120]}")
                    return None
                data = await resp.json(content_type=None)
                return data if isinstance(data, list) else None
    except Exception as e:
        print(f"[REVIEW] 拉取 diff 失败: {type(e).__name__}: {e}")
        return None


async def review_commit(sha: str, title: str = "") -> str:
    """审查单个提交；无风险/未启用/拉取失败均返回空串，不影响提交播报。"""
    if not COMMIT_REVIEW_ENABLED or not GITLAB_TOKEN or not sha:
        return ""
    diffs = await _fetch_commit_diff(sha)
    if not diffs:
        return ""
    findings: list[dict] = []
    for item in diffs[:MAX_FILES]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("new_path") or item.get("old_path") or "").strip()
        if not _is_reviewable(path):
            continue
        diff = str(item.get("diff") or "")
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS] + "\n…（diff 已截断）"
        findings.extend(_review_path(path, _added_lines(diff)))
    title_text = str(title or "").strip()
    if len(title_text) < 8:
        findings.append(_finding("P2", "提交信息", "<commit>", 1,
                                 "提交说明过短", "补充本次改动目的与影响范围"))
    findings = _dedupe(findings)
    findings.sort(key=lambda f: (_SEVERITY_RANK[f["severity"]], f["path"], f["line"]))
    findings = [f for f in findings
                if _SEVERITY_RANK[f["severity"]] <= _SEVERITY_RANK[MIN_SEVERITY]]
    if not findings:
        return ""
    return _render(sha, title_text, findings[:MAX_FINDINGS])
