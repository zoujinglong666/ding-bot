# -*- coding: utf-8 -*-
"""GitLab 工具：代码检索 + 创建合并请求。

代码检索供群友询问 ctmy_erp_vue 公共组件用法时取证；合并请求仅由确定性命令调用，
不进入模型工具目录。两条链路复用 pipeline_service 的 GitLab 凭证与项目配置。
"""
import json
import os
import re
import urllib.parse

import aiohttp
from dotenv import load_dotenv

load_dotenv()

from pipeline_service import (
    GITLAB_BASE_URL,
    GITLAB_BRANCH,
    GITLAB_PROJECT,
    GITLAB_TOKEN,
    GITLAB_VERIFY,
)

MAX_TREE_ITEMS = 120
MAX_FILE_LINES = 320
MAX_SEARCH_HITS = 8
_API_TIMEOUT = 30
_SAFE_PATH_RE = re.compile(r"^[\w\u4e00-\u9fa5./\-+ ]+$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]*$")
DEFAULT_MR_SOURCE = os.getenv("GITLAB_MR_SOURCE_BRANCH", "master-release").strip()
DEFAULT_MR_TARGET = os.getenv("GITLAB_MR_TARGET_BRANCH", "uat").strip()
# 只允许读取业务源码与文档；.env / 构建产物 / 依赖目录等绝不进入模型上下文。
ALLOWED_PATH_ROOTS = ("src", "docs")
_DENY_SEGMENTS = {".git", "node_modules", "dist", "build", "coverage", ".idea", ".vscode"}
_DENY_SUBSTRINGS = (".env", "id_rsa", ".pem", ".key", ".p12", ".pfx")


def _is_path_allowed(path: str) -> bool:
    p = str(path or "").strip().strip("/").replace("\\", "/")
    if not p:
        return False
    lower = p.lower()
    if any(seg in _DENY_SEGMENTS for seg in lower.split("/")):
        return False
    if any(marker in lower for marker in _DENY_SUBSTRINGS):
        return False
    return lower.split("/")[0] in ALLOWED_PATH_ROOTS


def _clean_path(raw, default: str = "") -> str | None:
    """规范化仓库内路径，拒绝绝对路径/越界字符，防止拼接出意外 API。"""
    value = str(raw if raw is not None else default).strip().strip("/")
    value = value.replace("\\", "/")
    while "//" in value:
        value = value.replace("//", "/")
    if not value:
        return ""
    if not _SAFE_PATH_RE.fullmatch(value):
        return None
    if any(part in (".", "..") for part in value.split("/")):
        return None
    return value


def _limit_lines(text: str, max_lines: int, line_width: int = 500) -> tuple[list[str], bool]:
    lines = str(text or "").splitlines()
    truncated = len(lines) > max_lines
    shown = lines[:max_lines] if truncated else lines
    out = []
    for line in shown:
        clean = line.rstrip("\r")
        if len(clean) > line_width:
            clean = clean[:line_width] + "…（本行过长已截断）"
        out.append(clean)
    return out, truncated


def _numbered(lines: list[str], start: int = 1) -> str:
    width = max(3, len(str(start + max(0, len(lines) - 1))))
    return "\n".join(f"{start + i:>{width}d} | {line}" for i, line in enumerate(lines))


def _numbered_pairs(pairs: list[tuple[int, str]]) -> str:
    width = max(3, max((len(str(n)) for n, _ in pairs), default=1))
    return "\n".join(f"{n:>{width}d} | {line}" for n, line in pairs)


async def _api_request(method: str, suffix: str, *, params: dict | None = None,
                       payload: dict | None = None, raw: bool = False,
                       error_prefix: str = "无法获取代码"):
    """统一 GitLab API 调用；返回 (结果, 错误)，错误串对用户可读。"""
    if not GITLAB_TOKEN:
        return None, f"{error_prefix}：GitLab 未启用（缺少 GITLAB_TOKEN 配置）"
    url = (f"{GITLAB_BASE_URL}/api/v4/projects/"
           f"{urllib.parse.quote(GITLAB_PROJECT, safe='')}{suffix}")
    timeout = aiohttp.ClientTimeout(total=_API_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(
                    method, url, params=params, json=payload,
                    headers={"PRIVATE-TOKEN": GITLAB_TOKEN},
                    ssl=GITLAB_VERIFY) as resp:
                text = await resp.text()
                if resp.status < 200 or resp.status >= 300:
                    body = text[:400].replace("\n", " ")
                    return None, f"{error_prefix}：GitLab 返回 HTTP {resp.status}（{body}）"
                if not text:
                    return None, ""
                if raw:
                    return text, ""
                # 必须解析完整响应体：截断后再 json.loads 会让大响应退化成字符串，
                # 导致 MR 查询/代码检索拿到 str 而不是 dict/list。
                try:
                    return json.loads(text), ""
                except (ValueError, TypeError):
                    return text, ""
    except Exception as e:
        return None, f"{error_prefix}：GitLab 请求异常 {type(e).__name__}: {e}"


async def _api_get(suffix: str, params: dict, raw: bool = False):
    """返回 (结果, 错误)；错误串以「未找到/无法获取」开头时不作为证据。"""
    return await _api_request("GET", suffix, params=params, raw=raw)


def _format_tree(items: list[dict], path: str, recursive: bool, shown: int) -> str:
    lines = []
    for item in items[:shown]:
        p = str(item.get("path") or "").strip()
        if not p:
            continue
        prefix = "[目录]" if item.get("type") == "tree" else "[文件]"
        lines.append(f"{prefix} {p}" + ("/" if item.get("type") == "tree" else ""))
    mode = "递归" if recursive else "当前层"
    header = (f"GitLab {GITLAB_BRANCH} 分支目录 {path or '/'}（{mode}，"
              f"共 {len(items)} 项，展示 {min(shown, len(lines))} 项）：")
    return header + "\n" + "\n".join(lines)


async def _tool_gitlab_tree(args: dict, ctx: dict) -> str:
    """列出仓库目录/文件；默认列出 src/components，便于定位公共组件。"""
    path = _clean_path(args.get("path"), "src/components")
    if path is None:
        return "路径参数不合法，只能传仓库内的相对路径（如 src/components/PlusTable）。"
    if not _is_path_allowed(path):
        return "无法获取代码：路径不在允许范围内（仅支持 src/、docs/ 下的源码与文档）。"
    try:
        max_items = max(1, min(int(args.get("max_items") or MAX_TREE_ITEMS), 300))
    except (TypeError, ValueError):
        max_items = MAX_TREE_ITEMS
    recursive = str(args.get("recursive", "1")).strip().lower() in ("1", "true", "yes")
    items: list[dict] = []
    for page in range(1, 6):
        data, err = await _api_get("/repository/tree", {
            "ref": GITLAB_BRANCH, "path": path,
            "recursive": "true" if recursive else "false",
            "per_page": "100", "page": str(page),
        })
        if err:
            return err
        if not isinstance(data, list):
            return "无法获取代码：GitLab 目录接口返回格式异常。"
        if not data:
            break
        items.extend(x for x in data if isinstance(x, dict))
        if len(data) < 100 or len(items) >= max_items:
            break
    if not items:
        return f"未找到 GitLab {GITLAB_BRANCH} 分支下的目录 {path or '/'}（或目录为空）。"
    return _format_tree(items, path, recursive, max_items)


async def _tool_gitlab_read_file(args: dict, ctx: dict) -> str:
    """读取仓库文本文件（带行号）；传 keyword 时只抽命中行及其上下文。"""
    path = _clean_path(args.get("path"))
    if not path:
        return "缺少 path 参数：请给出仓库内文件路径，如 src/components/PlusTable/src/index.vue。"
    if not _is_path_allowed(path):
        return "无法获取代码：路径不在允许范围内（仅支持 src/、docs/ 下的源码与文档）。"
    try:
        max_lines = max(1, min(int(args.get("max_lines") or MAX_FILE_LINES), 600))
    except (TypeError, ValueError):
        max_lines = MAX_FILE_LINES
    try:
        context = max(0, min(int(args.get("context_lines") or 8), 30))
    except (TypeError, ValueError):
        context = 8
    keyword = str(args.get("keyword") or "").strip()
    suffix = "/repository/files/" + urllib.parse.quote(path, safe="") + "/raw"
    text, err = await _api_get(suffix, {"ref": GITLAB_BRANCH}, raw=True)
    if err:
        if "HTTP 404" in err:
            return f"未找到 GitLab {GITLAB_BRANCH} 分支下的文件 {path}。"
        return err
    if text is None:
        return "无法获取代码：GitLab 文件接口返回空结果。"
    if "\x00" in text:
        return f"无法读取 {path}：这是二进制文件，不是文本源码。"
    all_lines = str(text).splitlines()
    if not all_lines:
        return f"GitLab {GITLAB_BRANCH} 分支文件 {path} 为空。"
    if keyword:
        kw = keyword.lower()
        hits = [i for i, line in enumerate(all_lines) if kw in line.lower()]
        if not hits:
            return (f"未找到 GitLab {GITLAB_BRANCH} 分支文件 {path} 中包含「{keyword}」的代码行；"
                    "可去掉 keyword 读取全文。")
        ranges: list[tuple[int, int]] = []
        for i in hits:
            start, end = max(0, i - context), min(len(all_lines) - 1, i + context)
            if ranges and start <= ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], end))
            else:
                ranges.append((start, end))
        pairs: list[tuple[int, str]] = []
        for start, end in ranges:
            for i in range(start, end + 1):
                line = all_lines[i].rstrip("\r")
                if len(line) > 500:
                    line = line[:500] + "…（本行过长已截断）"
                pairs.append((i + 1, line))
                if len(pairs) >= max_lines:
                    break
            if len(pairs) >= max_lines:
                break
        head = (f"GitLab {GITLAB_BRANCH} 分支文件 {path}（按关键字「{keyword}」命中 {len(hits)} 处，"
                f"展示 {len(pairs)} 行/共 {len(all_lines)} 行）：")
        return head + "\n```\n" + _numbered_pairs(pairs) + "\n```"
    lines, truncated = _limit_lines(text, max_lines)
    head = f"GitLab {GITLAB_BRANCH} 分支文件 {path}（{len(all_lines)} 行）："
    if truncated:
        head += f"\n（仅展示前 {max_lines} 行，后续内容已省略）"
    return head + "\n```\n" + _numbered(lines) + "\n```"


def _format_search(hits: list[dict], query: str, shown: int) -> str:
    lines = []
    for hit in hits[:shown]:
        path = str(hit.get("path") or hit.get("filename") or "").strip()
        if not path:
            continue
        start = hit.get("startline")
        try:
            start_line = max(1, int(start))
        except (TypeError, ValueError):
            start_line = 1
        snippet, clip = _limit_lines(hit.get("data") or "", 12, line_width=400)
        url = (f"{GITLAB_BASE_URL}/{GITLAB_PROJECT}/-/blob/"
               f"{urllib.parse.quote(GITLAB_BRANCH, safe='')}/"
               f"{urllib.parse.quote(path, safe='/')}#L{start_line}")
        lines.append(f"- {path}:{start_line}（{url}）")
        lines.append(_numbered(snippet, start_line))
        if clip:
            lines.append("  …（命中片段已截断）")
    header = (f"GitLab {GITLAB_BRANCH} 分支代码搜索「{query}」命中 {len(hits)} 处，"
              f"展示 {min(shown, len(hits))} 段：")
    return header + "\n" + "\n".join(lines)


async def _tool_gitlab_search_code(args: dict, ctx: dict) -> str:
    """按关键词搜索源码；默认限定 src/，避免扫到配置/密钥文件。"""
    query = str(args.get("query") or args.get("keyword") or "").strip()
    if len(query) < 2:
        return "搜索词太短：请提供至少 2 个字符的组件名或关键字（如 PlusTable、v-hasPermi）。"
    path = _clean_path(args.get("path"), "src")
    if path is None:
        return "路径参数不合法，只能传仓库内的相对路径（如 src/components）。"
    if not _is_path_allowed(path):
        return "无法获取代码：路径不在允许范围内（仅支持 src/、docs/ 下的源码与文档）。"
    try:
        shown = max(1, min(int(args.get("max_hits") or MAX_SEARCH_HITS), 20))
    except (TypeError, ValueError):
        shown = MAX_SEARCH_HITS
    params = {"scope": "blobs", "search": query, "ref": GITLAB_BRANCH,
              "per_page": "20"}
    if path:
        params["path"] = path
    data, err = await _api_get("/search", params)
    if err:
        if "HTTP 403" in err or "HTTP 400" in err:
            return f"无法获取代码：GitLab 代码搜索不可用（{err}）。可以改用 gitlab_tree + gitlab_read_file。"
        return err
    if not isinstance(data, list):
        return "无法获取代码：GitLab 搜索接口返回格式异常。"
    hits = [x for x in data if isinstance(x, dict)
            and _is_path_allowed(str(x.get("path") or x.get("filename") or ""))]
    if not hits:
        return (f"未找到 GitLab {GITLAB_BRANCH} 分支中与「{query}」相关的代码"
                f"（限定 {path or 'src'}，且仅允许 src/、docs/）。")
    return _format_search(hits, query, shown)


# ---------- 合并请求（仅确定性命令调用，不暴露给模型工具目录） ----------

def _clean_branch(raw, default: str = "") -> str | None:
    value = str(raw if raw is not None else default).strip()
    if not value or not _BRANCH_RE.fullmatch(value) or "//" in value or value.endswith("/"):
        return None
    return value


def _is_no_merge_diff(err: str) -> bool:
    text = str(err or "").lower()
    markers = (
        "no source branch differences", "already up to date", "no diffs",
        "没有差异", "没有可合并", "无差异",
    )
    return any(marker in text for marker in markers)


async def _find_open_merge_request(source_branch: str, target_branch: str) -> tuple[dict | None, str]:
    data, err = await _api_request(
        "GET", "/merge_requests",
        params={"source_branch": source_branch, "target_branch": target_branch,
                "state": "opened", "order_by": "created_at", "sort": "desc",
                "per_page": "1"},
        error_prefix="无法查询合并请求")
    if err:
        return None, err
    if not isinstance(data, list):
        return None, "无法查询合并请求：GitLab 合并请求接口返回格式异常。"
    return (data[0] if data and isinstance(data[0], dict) else None), ""


async def _latest_commit(branch: str) -> dict:
    data, err = await _api_request(
        "GET", "/repository/commits",
        params={"ref_name": branch, "per_page": "1"},
        error_prefix="无法读取提交")
    if err or not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return {}
    commit = data[0]
    message = str(commit.get("title") or commit.get("message") or "").strip()
    return {"subject": message.splitlines()[0].strip() if message else "",
            "sha": str(commit.get("id") or "")[:12]}


def _mr_result(mr: dict, created: bool, duplicate: bool = False) -> dict:
    iid = mr.get("iid") or "?"
    title = str(mr.get("title") or "").strip()
    web_url = str(mr.get("web_url") or "").strip()
    verb = "已创建" if created else "已存在"
    return {
        "ok": True,
        "created": created,
        "duplicate": duplicate,
        "web_url": web_url,
        "iid": iid,
        "title": title,
        "source_branch": str(mr.get("source_branch") or ""),
        "target_branch": str(mr.get("target_branch") or ""),
        "message": f"合并请求 !{iid} {verb}" + (f"：{title}" if title else ""),
    }


async def create_merge_request(source_branch: str | None = None,
                               target_branch: str | None = None,
                               *, title: str | None = None,
                               description: str | None = None,
                               requested_by: str = "") -> dict:
    """创建（或复用）source -> target 的开放合并请求，返回可发送给用户的链接。"""
    source = _clean_branch(source_branch, DEFAULT_MR_SOURCE or "master-release")
    target = _clean_branch(target_branch, DEFAULT_MR_TARGET or "uat")
    if not source or not target:
        return {"ok": False, "error": "分支名不合法，只允许字母、数字、点、下划线、斜杠和连字符。"}
    if source == target:
        return {"ok": False, "error": f"源分支和目标分支相同（{source}），无需创建合并请求。"}

    existing, err = await _find_open_merge_request(source, target)
    if err:
        return {"ok": False, "error": err}
    if existing:
        return _mr_result(existing, created=False, duplicate=True)

    commit = await _latest_commit(source)
    mr_title = str(title or "").strip() or commit.get("subject") or (
        f"Merge branch '{source}' into '{target}'")
    mr_title = mr_title[:200]
    desc = str(description or "").strip() or "\n".join([
        f"由钉钉机器人发起：{source} → {target}。",
        f"申请人：{requested_by}" if requested_by else "",
        f"源分支最新提交：{commit.get('sha')} {commit.get('subject')}" if commit.get("sha") else "",
    ]).strip()

    data, err = await _api_request(
        "POST", "/merge_requests",
        payload={"source_branch": source, "target_branch": target,
                 "title": mr_title, "description": desc,
                 "squash": False, "remove_source_branch": False},
        error_prefix="无法创建合并请求")
    if err:
        lowered = err.lower()
        if _is_no_merge_diff(err):
            return {"ok": True, "created": False, "no_changes": True,
                    "message": f"{source} 与 {target} 当前没有待合并差异，无需创建合并请求。"}
        if "already exists" in lowered:
            existing, _ = await _find_open_merge_request(source, target)
            if existing:
                return _mr_result(existing, created=False, duplicate=True)
        if "403" in err or "insufficient_scope" in lowered:
            err += "（请确认 GITLAB_TOKEN 具备 api 权限）"
        return {"ok": False, "error": err}
    if not isinstance(data, dict) or not data.get("web_url"):
        return {"ok": False, "error": "无法创建合并请求：GitLab 返回结果缺少 web_url。"}
    return _mr_result(data, created=True)
