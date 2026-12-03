# -*- coding: utf-8 -*-
"""GitLab 只读代码检索工具：供群友询问 ctmy_erp_vue 公共组件用法时取证。

复用 pipeline_service 的 GitLab 凭证/分支配置，绝不写操作；
所有结果都带分支与文件路径，便于模型引用真实代码回答。
"""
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


async def _api_get(suffix: str, params: dict, raw: bool = False):
    """返回 (结果, 错误)；错误串以「未找到/无法获取」开头时不作为证据。"""
    if not GITLAB_TOKEN:
        return None, "无法获取代码：GitLab 代码检索未启用（缺少 GITLAB_TOKEN 配置）"
    url = (f"{GITLAB_BASE_URL}/api/v4/projects/"
           f"{urllib.parse.quote(GITLAB_PROJECT, safe='')}{suffix}")
    timeout = aiohttp.ClientTimeout(total=_API_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                    url, params=params,
                    headers={"PRIVATE-TOKEN": GITLAB_TOKEN},
                    ssl=GITLAB_VERIFY) as resp:
                if resp.status != 200:
                    body = (await resp.text())[:200].replace("\n", " ")
                    return None, f"无法获取代码：GitLab 返回 HTTP {resp.status}（{body}）"
                return (await resp.text(), "") if raw else (
                    await resp.json(content_type=None), "")
    except Exception as e:
        return None, f"无法获取代码：GitLab 请求异常 {type(e).__name__}: {e}"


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
