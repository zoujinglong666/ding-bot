# -*- coding: utf-8 -*-
"""外部 MCP 服务器统一接入：单一只读入口（模式对齐 agent_reach）。

设计约束：
- 只读白名单：每个 server 显式声明 allow_tools，白名单外的工具一律拒绝
  （I5：不可信能力默认 deny）；本工具不做写操作，写类 MCP 能力不进注册表。
- 失败必告（I3/I4）：所有异常统一 FAIL_PREFIX 前缀，该前缀登记在
  tool_evidence._tool_failed，失败结果不缓存、不被当证据。
- 单一入口：模型只见一个 mcp 工具（server+tool+args），可用目录在拒绝
  信息里自描述，不另建注册表副本。

环境变量：
- MCP_SERVERS  JSON 数组（可选；未配置时用内置免 key 只读服务）：
  [{"name": "amap", "url": "https://mcp.amap.com/mcp?key=<AMAP_KEY>",
    "allow_tools": ["maps_weather", "maps_text_search", "maps_geo"]},
   {"name": "fetcher", "command": "npx", "args": ["-y", "fetcher-mcp"],
    "allow_tools": ["fetch"]}]
  url 走 streamable HTTP（远程）；command 走本地 stdio 子进程。
  key 放在 URL 查询参数里（高德/Tavily 官方推荐方式），不要提交进仓库。
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
from contextlib import asynccontextmanager
from urllib.parse import quote

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

FAIL_PREFIX = "MCP 工具调用失败"

# 内置免 key 只读服务：开箱即用；配置 MCP_SERVERS 后以配置为准（整体替换）
DEFAULT_SERVERS: list[dict] = [
    {
        "name": "deepwiki",
        "url": "https://mcp.deepwiki.com/mcp",
        "allow_tools": ["ask_wiki_question", "read_wiki_structure",
                        "read_wiki_contents"],
    },
    {
        "name": "context7",
        "url": "https://mcp.context7.com/mcp",
        "allow_tools": ["resolve-library-id", "get-library-docs"],
    },
]


def load_servers() -> list[dict]:
    """读取 MCP_SERVERS 配置；非法 JSON 视为未配置（返回内置默认）。"""
    raw = str(os.getenv("MCP_SERVERS") or "").strip()
    if not raw:
        return [dict(s) for s in DEFAULT_SERVERS]
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[MCP] MCP_SERVERS 不是合法 JSON，忽略：{e}")
        return []
    if not isinstance(parsed, list):
        print("[MCP] MCP_SERVERS 必须是 JSON 数组，忽略")
        return []
    return [s for s in parsed if isinstance(s, dict) and s.get("name")]


def tool_allowed(server: dict, tool: str) -> bool:
    """只读白名单：allow_tools 支持 fnmatch 通配（如 maps_*）。"""
    patterns = server.get("allow_tools") or []
    return any(fnmatch.fnmatch(tool, str(p)) for p in patterns)


def _stdio_params(cfg: dict) -> StdioServerParameters:
    command = str(cfg.get("command") or "").strip()
    argv = [str(a) for a in (cfg.get("args") or [])]
    if os.name == "nt" and command.lower().rstrip(".cmd") in {"npx", "uvx", "uv"}:
        # Windows 上 npx/uvx 实为 .cmd，子进程直启会失败，统一用 cmd /c 包一层
        return StdioServerParameters(command="cmd", args=["/c", command, *argv])
    return StdioServerParameters(command=command, args=argv)


@asynccontextmanager
async def _open_session(cfg: dict):
    """按配置建立 MCP 会话：url → streamable HTTP；command → stdio。"""
    url = str(cfg.get("url") or "").strip()
    if not url and not str(cfg.get("command") or "").strip():
        raise ValueError(f"{cfg.get('name')} 既没有 url 也没有 command")
    if url:
        async with streamable_http_client(url) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
        return
    async with stdio_client(_stdio_params(cfg)) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


_COORD_RE = re.compile(r"^-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?$")
_SIZE_RE = re.compile(r"^\d{2,4}\*\d{2,4}$")


def _amap_key(servers: list[dict]) -> str:
    """从 MCP_SERVERS 里 amap url 的查询参数解析 key（key 只配置一处）。"""
    from urllib.parse import urlparse, parse_qs
    for s in servers:
        if s.get("name") == "amap":
            q = parse_qs(urlparse(str(s.get("url") or "")).query)
            return str((q.get("key") or [""])[0]).strip()
    return ""


def _static_map_url(key: str, location: str, zoom=16, size="600*300") -> str:
    """高德静态地图 URL（REST API，返回 PNG）；key 必须已配置。"""
    if not key:
        raise ValueError("amap 配置的 url 里没有 key，无法生成静态地图")
    zoom = int(zoom or 16)
    if not (1 <= zoom <= 17):
        zoom = 16
    size = str(size or "600*300")
    if not _SIZE_RE.fullmatch(size):
        size = "600*300"
    return (f"![地图](https://restapi.amap.com/v3/staticmap"
            f"?location={location}&zoom={zoom}&size={size}"
            f"&markers=mid,0xFF0000,A:{location}&key={quote(key)})")


async def _amap_static_map(cfgs: list[dict], args: dict, timeout: float) -> str:
    """staticmap 伪工具：restapi.amap.com 静态地图（不是 MCP 工具，本地拼 URL）。

    地名中心点复用 geo 解析；zoom[1,17] 默认 16（街道级），size 最大 1024*1024。
    """
    async def _run() -> str:
        prepared = await _prepare_amap_args(
            lambda s, t, a: call_mcp_tool(s, t, a, servers=cfgs, timeout=timeout),
            {"location": str(args.get("location") or "").strip()})
        location = str(prepared.get("location") or "")
        if not _COORD_RE.fullmatch(location):
            raise ValueError(f"无法解析地图中心点：{location!r}")
        return _static_map_url(_amap_key(cfgs), location,
                               args.get("zoom"), args.get("size"))

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except Exception as e:  # noqa: BLE001
        print(f"[MCP] amap.staticmap 失败: {type(e).__name__}: {e}")
        return f"{FAIL_PREFIX}：amap.staticmap {type(e).__name__}: {str(e)[:200]}"


async def _prepare_amap_args(call_fn, args: dict) -> dict:
    """高德参数适配（唯一实现点）：around_search 的 location 只收坐标。

    模型给的中心地标是地名（如「深圳市龙华区创通新科大厦」），这里先走
    maps_geo 解析成坐标再搜周边——计划层不靠 $1 引用串两跳（geo 的 JSON
    输出抽不出可引用字段，2026-12-16 trace t05d66860 二次事故）。
    """
    args = dict(args or {})
    location = str(args.get("location") or "").strip()
    if not location or _COORD_RE.fullmatch(location):
        return args
    geo_raw = await call_fn("amap", "maps_geo", {"address": location})
    try:
        first = json.loads(geo_raw)["results"][0]
        coords = str(first.get("location") or "").strip()
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        coords = ""
    if not _COORD_RE.fullmatch(coords):
        raise ValueError(f"无法把「{location}」解析为坐标：{geo_raw[:120]}")
    args["location"] = coords
    return args


async def call_mcp_tool(server: str, tool: str, args: dict, *,
                        servers: list[dict] | None = None,
                        timeout: float = 30.0) -> str:
    """调用 MCP 工具并返回文本；所有失败都带 FAIL_PREFIX（I3/I4）。"""
    cfgs = servers if servers is not None else load_servers()
    cfg = next((s for s in cfgs if s.get("name") == server), None)
    if cfg is None:
        names = ", ".join(str(s.get("name") or "") for s in cfgs)
        return f"参数校验失败：没有「{server}」这个 MCP 服务；可用：{names}"
    if not tool_allowed(cfg, tool):
        allowed = ", ".join(str(p) for p in (cfg.get("allow_tools") or []))
        return (f"参数校验失败：「{tool}」不在 {server} 的只读白名单内；"
                f"允许：{allowed}")

    # staticmap 是 restapi.amap.com 的 REST 能力，不是 MCP 工具：本地拼 URL，不开会话
    if server == "amap" and tool == "staticmap":
        return await _amap_static_map(cfgs, args, timeout)

    async def _run() -> str:
        async with _open_session(cfg) as session:
            listing = await session.list_tools()
            names = [t.name for t in listing.tools]
            if tool not in names:
                return (f"参数校验失败：{server} 没有「{tool}」这个工具；"
                        f"可用：{', '.join(names)}")
            if server == "amap" and tool == "maps_around_search":
                call_args = await _prepare_amap_args(
                    lambda s, t, a: call_mcp_tool(s, t, a, servers=cfgs,
                                                  timeout=timeout),
                    dict(args or {}))
            else:
                call_args = dict(args or {})
            result = await session.call_tool(tool, call_args)
            parts = [getattr(c, "text", "") for c in (result.content or [])]
            parts = [p for p in parts if p]
            text = "\n".join(parts) if parts else "工具未返回内容"
            # 周边搜索成功后自动带一张静态地图，答复可直接引用
            if (server == "amap" and tool == "maps_around_search"
                    and text and not text.startswith(FAIL_PREFIX)):
                key = _amap_key(cfgs)
                if key:
                    loc = str(call_args.get("location") or "")
                    if _COORD_RE.fullmatch(loc):
                        text += ("\n\n静态地图：" + _static_map_url(key, loc))
            return text

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except Exception as e:  # noqa: BLE001
        print(f"[MCP] {server}.{tool} 调用失败: {type(e).__name__}: {e}")
        return f"{FAIL_PREFIX}：{server}.{tool} {type(e).__name__}: {str(e)[:200]}"


async def _tool_mcp(args: dict, ctx: dict) -> str:
    """registry 入口：server + tool + args（dict 或 JSON 字符串）。"""
    args = dict(args or {})
    server = str(args.get("server") or "").strip()
    tool = str(args.get("tool") or "").strip()
    if not server or not tool:
        catalog = "; ".join(
            f"{s.get('name')}（{', '.join(str(p) for p in (s.get('allow_tools') or []))}）"
            for s in load_servers())
        return f"参数校验失败：请传 server 和 tool；可用服务：{catalog}"
    raw = args.get("args")
    if isinstance(raw, str):
        try:
            tool_args = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as e:
            return f"参数校验失败：args 不是合法 JSON：{e}"
    elif isinstance(raw, dict):
        tool_args = raw
    else:
        tool_args = {}
    return await call_mcp_tool(server, tool, tool_args)
