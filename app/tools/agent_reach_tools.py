# -*- coding: utf-8 -*-
"""Agent Reach 对接：把外部平台（小红书 / B站 / YouTube / GitHub / V2EX / X / Reddit / 雪球…）
变成机器人可直接调用的**只读**工具。

为什么是子进程而不是把 agent-reach 装进本仓库
--------------------------------------------
`agent-reach` 自己管渠道依赖、登录会话和专用浏览器（`~/.agent-reach/`），
升级也由它自己完成。本仓库只需要一个稳定的调用口径：

    agent-reach <channel> <action> [args]
    agent-reach read <url>
    agent-reach channels          # 渠道/动作/参数的唯一权威

所以这里**不复写渠道目录**：每次从 `agent-reach channels` 读一遍再校验。
上游新增渠道或动作，本仓库不用改代码（AGENTS.md：同类判断只允许有一份）。

安全边界
--------
1. 只读：`channel` / `action` 必须在 `channels` 目录里，管理命令
   （`setup` / `add` / `remove` / `login` / `update` / `uninstall`…）不在目录里，
   所以模型传 `channel="add"` 会被参数校验挡下，不会误改本机环境。
2. 不拼命令行：`create_subprocess_exec` 收列表参数，`shell=False`，关键词不做字符串拼接。
3. 链接先过 `app.agent_core.web_fetch.assert_public_url`：私网/本机地址一律拒绝，
   与 `fetch_url` 用同一条安全口径。
4. 失败如实上报（I3）：错误码翻成中文说明 + 下一步，绝不返回半个结果冒充答案。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

from app.agent_core.web_fetch import assert_public_url
from app.integrations.dws_client import NO_WINDOW_FLAGS, _decode, _kill_proc

# 失败结果统一前缀：tool_evidence._tool_failed 靠它判定「不可作为证据」。
FAIL_PREFIX = "外部平台查询失败"

#: `agent-reach channels` 目录缓存（秒）。渠道是否登录会变，但动作表很少变。
_CATALOG_TTL = 900.0
_catalog_cache: dict | None = None
_catalog_at = 0.0
_catalog_lock: asyncio.Lock | None = None

#: 本进程内单次调用的默认预算；外层 execute_tool 默认 90s，这里留出回收时间。
DEFAULT_TIMEOUT = float(os.getenv("AGENT_REACH_TIMEOUT", "60"))

#: 搜索类结果与正文的截断上限（正文给模型读，搜索给标题+摘要）。
_SEARCH_TEXT_CHARS = 300
_SEARCH_TOTAL_CHARS = 4000
_READ_TEXT_CHARS = 12000

_MANAGEMENT_WORDS = frozenset({
    "setup", "add", "remove", "login", "logout", "update", "uninstall",
    "configure", "doctor", "check", "browser", "skill", "help", "version",
})


class AgentReachNotFound(RuntimeError):
    """本机没有 agent-reach 可执行文件。"""


class AgentReachBroken(RuntimeError):
    """agent-reach 在，但这次没能给出可解析的 JSON。"""


def find_agent_reach() -> list[str]:
    """定位 agent-reach 命令。

    uv tool 的入口脚本在 `~/.local/bin`，机器人多半由计划任务/后台启动，
    PATH 里不一定有它，所以按「PATH → uv 默认 bin → 旧版安装位置」依次找。
    """
    name = "agent-reach"
    candidates: list[str] = []
    found = shutil.which(name)
    if found:
        candidates.append(found)
    home = Path.home()
    exe = ".exe" if os.name == "nt" else ""
    candidates += [
        str(home / ".local" / "bin" / f"{name}{exe}"),
        str(home / ".agent-reach" / "bin" / f"{name}{exe}"),
        str(home / ".cargo" / "bin" / f"{name}{exe}"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return _wrap_executable(path)
    raise AgentReachNotFound(
        "未检测到 agent-reach 命令（安装：uv tool install "
        "https://github.com/Panniantong/Agent-Reach/releases/latest/download/agent-reach.zip"
        " && agent-reach setup）")


def _wrap_executable(path: str) -> list[str]:
    """Windows 的 .cmd/.bat 不能被 create_subprocess_exec 直接执行，包一层 cmd.exe。"""
    if os.name == "nt" and path.lower().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC") or "cmd.exe", "/c", path]
    return [path]


async def _run_cli(args: list[str], timeout: float) -> tuple[str, int, bool]:
    """执行 agent-reach，返回 (stdout, 退出码, 是否超时)；超时/取消都会回收子进程。"""
    prefix = find_agent_reach()
    proc = await asyncio.create_subprocess_exec(
        *prefix, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_FLAGS,
    )
    try:
        stdout, _stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        await _kill_proc(proc)
        return "", 124, True
    except asyncio.CancelledError:
        await _kill_proc(proc)
        raise
    except Exception:
        await _kill_proc(proc)
        raise
    return _decode(stdout).strip(), int(proc.returncode or 0), False


def _parse_json(raw: str) -> dict | None:
    """agent-reach 1.6+ 每条命令输出恰好一个 JSON 对象；不是 JSON 就当异常处理。"""
    text = (raw or "").lstrip("\ufeff").strip()
    if not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _action_entry(catalog: dict, channel: str, action: str) -> dict | None:
    for ch in catalog.get("channels") or []:
        if not isinstance(ch, dict) or str(ch.get("name") or "") != channel:
            continue
        for act in ch.get("actions") or []:
            if isinstance(act, dict) and str(act.get("name") or "") == action:
                return act
    return None


def _channel_names(catalog: dict) -> list[str]:
    return [str(ch.get("name") or "") for ch in catalog.get("channels") or []
            if isinstance(ch, dict)]


def _action_names(catalog: dict, channel: str) -> list[str]:
    for ch in catalog.get("channels") or []:
        if isinstance(ch, dict) and str(ch.get("name") or "") == channel:
            return [str(act.get("name") or "") for act in ch.get("actions") or []
                    if isinstance(act, dict)]
    return []


async def read_catalog(timeout: float | None = None) -> dict:
    """读 `agent-reach channels`（进程内缓存）。渠道/动作的唯一权威在这里。"""
    global _catalog_cache, _catalog_at, _catalog_lock
    now = time.monotonic()
    if _catalog_cache is not None and now - _catalog_at < _CATALOG_TTL:
        return _catalog_cache
    if _catalog_lock is None:
        _catalog_lock = asyncio.Lock()
    async with _catalog_lock:
        now = time.monotonic()
        if _catalog_cache is not None and now - _catalog_at < _CATALOG_TTL:
            return _catalog_cache
        budget = min(timeout or DEFAULT_TIMEOUT, 20.0)
        raw, _code, timed_out = await _run_cli(["channels"], budget)
        if timed_out:
            raise AgentReachBroken("读取 agent-reach 渠道目录超时")
        data = _parse_json(raw)
        if not data or not data.get("ok") or not data.get("channels"):
            raise AgentReachBroken("读取 agent-reach 渠道目录失败（输出不是预期 JSON）")
        _catalog_cache = data
        _catalog_at = now
        return data


def reset_catalog_cache() -> None:
    """测试与回放用：清掉目录缓存，让下一次调用重新读 CLI。"""
    global _catalog_cache, _catalog_at
    _catalog_cache = None
    _catalog_at = 0.0


#: 模型可以额外给的筛选参数；是否真正生效由 `agent-reach channels` 里该动作声明的
#: 参数表决定（未声明的直接报错，不做静默丢弃）。
_FILTER_KEYS = ("lang", "city", "location")


def _build_args(
    entry: dict, *, channel: str, action: str, query: str,
    limit: int | None, backend: str, timeout: float,
    options: dict[str, str] | None = None,
) -> list[str]:
    """按 channels 目录里声明的参数表拼 argv（位置参数在前，选项在后）。"""
    params = [p for p in entry.get("params") or [] if isinstance(p, dict)]
    required = [str(p.get("name") or "") for p in params if p.get("required")]
    optional = {str(p.get("name") or ""): p for p in params if not p.get("required")}
    usage = entry.get("usage") or ""

    if len(required) > 1:
        # 一个 query 填不满多个必填参数：如实说清楚，交给模型按 usage 重试。
        raise ValueError(
            f"{channel} {action} 需要多个参数（{', '.join(required)}），"
            f"请改用单参数动作；用法：{usage}")

    args = [channel, action]
    if required:
        if not query:
            raise ValueError(f"{channel} {action} 缺少必填参数 {required[0]}；"
                             f"用法：{usage}")
        args.append(query)
    elif query:
        if "query" not in optional:
            # 静默丢弃关键词 = 把「没查」冒充成「没有」。热门/榜单类动作按关键词搜会答非所问。
            raise ValueError(f"{channel} {action} 不接受关键词；"
                             f"如需按关键词搜索请改用 search 动作；用法：{usage}")
        args += ["--query", query]

    for key, value in (options or {}).items():
        if key not in optional:
            raise ValueError(f"{channel} {action} 不接受参数 {key}；用法：{usage}")
        args += [f"--{key}", value]

    if limit is not None and "limit" in optional:
        args += ["--limit", str(limit)]
    if backend:
        allowed = [str(b) for b in entry.get("backends") or []]
        allowed += [str(b) for b in entry.get("public_web") or []]
        allowed.append("public-web")
        if backend not in allowed:
            raise ValueError(f"{channel} {action} 不支持 backend={backend}；"
                             f"可选：{', '.join(dict.fromkeys(allowed))}")
        args += ["--backend", backend]
    args += ["--timeout", f"{timeout:g}"]
    return args


def _format_items(channel: str, action: str, data: dict) -> str:
    """把统一信封里的 items 渲染成模型能直接引用的文本。"""
    items = [it for it in (data.get("items") or []) if isinstance(it, dict)]
    backend = str(data.get("backend") or "").strip()
    head = f"外部平台「{channel or '自动识别'}」{action or 'read'}结果（{len(items)} 条"
    head += f"，来源 {backend}）" if backend else "）"
    if not items:
        return (f"{head}：平台返回 0 条（可能是关键词太窄，或该平台没有相关内容）；"
                "请如实说明没有找到，不要编造")

    one = len(items) == 1
    text_cap = _READ_TEXT_CHARS if one else _SEARCH_TEXT_CHARS
    lines = [head + "："]
    for i, item in enumerate(items, 1):
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        author = str(item.get("author") or "").strip()
        published = str(item.get("published_at") or "").strip()
        body = str(item.get("text") or "").strip()
        label = title or url or "（无标题）"
        if one:
            lines.append(f"{i}. {label}")
        elif url:
            lines.append(f"{i}. [{label}]({url})")
        else:
            lines.append(f"{i}. {label}")
        if one and url:
            lines.append(f"   链接：{url}")
        meta = "｜".join(x for x in (
            f"作者：{author}" if author else "",
            f"发布：{published}" if published else "") if x)
        if meta:
            lines.append(f"   {meta}")
        if body:
            clipped = body[:text_cap]
            if len(body) > text_cap:
                clipped += f"…（正文共 {len(body)} 字，已截断）"
            if one:
                lines.append("   正文：")
                lines.append(clipped)
            else:
                lines.append("   " + " ".join(clipped.split()))
    out = "\n".join(lines)
    return out if one else out[:_SEARCH_TOTAL_CHARS]


def _format_error(channel: str, action: str, err: dict) -> str:
    """错误码 → 中文说明 + 可执行的下一步。绝不把失败包装成结果。"""
    code = str(err.get("code") or "").strip()
    message = str(err.get("message") or "").strip()
    hint = str(err.get("hint") or "").strip()
    who = channel or "该平台"
    if code == "NEED_LOGIN":
        return (f"{FAIL_PREFIX}：{who} 需要登录。请管理员运行 "
                f"`agent-reach login {channel}`，本人扫码后再试")
    if code == "NEED_SETUP":
        return (f"{FAIL_PREFIX}：{who} 缺少依赖或密钥。"
                f"管理员可运行 `agent-reach add {channel}`；{message or hint}")
    if code == "TIMEOUT":
        return f"{FAIL_PREFIX}：{who} 响应超时，请稍后再试"
    if code == "RATE_LIMITED":
        return f"{FAIL_PREFIX}：{who} 被平台限流，请过几分钟再试（{message}）"
    if code == "PLATFORM_BLOCKED":
        return (f"{FAIL_PREFIX}：{who} 要求人工验证（验证码/风控），"
                "需要本人在官方页面处理后才能继续")
    if code == "BUSY":
        return f"{FAIL_PREFIX}：{who} 专用浏览器排队中，请稍后再试"
    if code == "NOT_FOUND":
        return f"{FAIL_PREFIX}：没有找到对应内容，请核对链接或 ID（{message}）"
    if code == "BAD_INPUT":
        return f"参数校验失败：{message or '参数不合法'}；{hint}"
    if code in ("UPSTREAM_BROKEN", ""):
        # hint 是上游写给 agent 的英文操作说明，转述给用户只会变成一串看不懂的英文。
        return f"{FAIL_PREFIX}：{who} 暂时不可用（{message or '上游没有返回原因'}）；请稍后再试"
    return f"{FAIL_PREFIX}：{who} {message or code}"


#: 声明了这两个动作的渠道 = 视频/音频平台：页面 HTML 里没有正文，只能靠字幕或转写。
_TRANSCRIPT_ACTIONS = ("subtitle", "transcribe")

#: 字幕失败原因 → 直接给用户看的中文说明（不带内部失败前缀）。
_TRANSCRIPT_NOTES = {
    "NEED_LOGIN": "该平台的字幕需要登录才能取，管理员执行 `agent-reach login {channel}` 后重试",
    "BAD_INPUT": "这个链接不是可识别字幕的视频",
    "NOT_FOUND": "该视频没有可用的字幕",
    "RATE_LIMITED": "平台限流，稍后再试",
    "PLATFORM_BLOCKED": "平台要求人工验证（验证码/风控），需要本人在官方页面处理后才能继续",
    "TIMEOUT": "字幕接口超时",
}


def _transcript_note(channel: str, err: dict) -> str:
    code = str(err.get("code") or "").strip()
    note = _TRANSCRIPT_NOTES.get(code)
    if note:
        return note.format(channel=channel)
    message = str(err.get("message") or "").strip()
    return f"字幕获取失败（{message or code or '上游没有返回原因'}）"


def _items_text(items) -> str:
    return "\n\n".join(
        str(it.get("text") or "").strip() for it in items
        if isinstance(it, dict) and str(it.get("text") or "").strip())


async def read_url_info(url: str, timeout: float | None = None) -> dict:
    """读一个链接的来源信息（平台归属 / 正文 / 是否有字幕），不渲染、不发消息。

    返回：
      platform   命中的平台渠道（如 `bilibili`）；空串 = 没识别出具体平台，调用方回落网页抓取
      text       平台给出的正文（拿到字幕时就是字幕全文）
      title      标题
      video      该渠道声明了 subtitle/transcribe（视频类：页面 HTML 里没有正文）
      transcript 是否真的拿到了字幕/转写
      note       给用户看的「缺什么」说明（中文，不含内部失败前缀）
      error      cli_missing / timeout / unparsed / 上游错误码

    只读：只调用 `read` 与该渠道声明的字幕动作。平台归属由 agent-reach 按 URL 路由，
    本仓库不维护平台域名表（AGENTS.md：同类判断只允许有一份）。
    """
    budget = min(float(timeout or DEFAULT_TIMEOUT), 25.0)
    info = {"platform": "", "text": "", "title": "", "video": False,
            "transcript": False, "note": "", "error": ""}
    try:
        raw, _code, timed_out = await _run_cli(
            ["read", url, "--timeout", f"{budget:g}"], budget + 5)
    except AgentReachNotFound:
        info["error"] = "cli_missing"
        return info
    except Exception as exc:  # noqa: BLE001 - 探测失败不能打断整轮答复
        info["error"] = f"spawn: {type(exc).__name__}"
        return info
    if timed_out:
        info["error"] = "timeout"
        return info
    data = _parse_json(raw)
    if data is None:
        info["error"] = "unparsed"
        return info

    channel = str(data.get("channel") or "").strip()
    # `web` 是通用网页渠道：命中它等于「没识别出具体平台」，交回 fetch_url。
    if channel and channel != "web":
        info["platform"] = channel
    items = [it for it in data.get("items") or [] if isinstance(it, dict)]
    info["text"] = _items_text(items)
    info["title"] = str(items[0].get("title") or "").strip() if items else ""
    if not data.get("ok"):
        info["error"] = str((data.get("error") or {}).get("code") or "error")
    if not info["platform"]:
        return info

    try:
        catalog = await read_catalog(budget)
        actions = _action_names(catalog, info["platform"])
    except Exception:  # noqa: BLE001 - 目录读不到不影响已有正文
        actions = []
    action = next((a for a in _TRANSCRIPT_ACTIONS if a in actions), "")
    if not action:
        return info

    info["video"] = True
    try:
        raw2, _code2, timed_out2 = await _run_cli(
            [info["platform"], action, url, "--timeout", f"{budget:g}"], budget + 5)
    except Exception as exc:  # noqa: BLE001
        info["note"] = _transcript_note(info["platform"],
                                        {"message": str(exc)[:120]})
        return info
    if timed_out2:
        info["note"] = _transcript_note(info["platform"], {"code": "TIMEOUT"})
        return info
    data2 = _parse_json(raw2) or {}
    if data2.get("ok"):
        text2 = _items_text([it for it in data2.get("items") or []
                             if isinstance(it, dict)])
        if text2.strip():
            info["text"] = text2
            info["transcript"] = True
            return info
        info["note"] = _TRANSCRIPT_NOTES["NOT_FOUND"]
        return info
    info["note"] = _transcript_note(info["platform"], data2.get("error") or {})
    return info


def _resolve_args(args: dict) -> tuple[str, str, str, str, int | None, str, dict[str, str]]:
    channel = str(args.get("channel") or "").strip().lower()
    action = str(args.get("action") or "").strip().lower()
    url = str(args.get("url") or "").strip()
    query = str(args.get("query") or "").strip()
    if not url and query.startswith(("http://", "https://")):
        url = query
        query = ""
    try:
        limit = int(args.get("limit")) if args.get("limit") not in (None, "") else None
    except (TypeError, ValueError):
        limit = None
    if limit is not None:
        limit = max(1, min(20, limit))
    backend = str(args.get("backend") or "").strip()
    options = {k: str(args.get(k)).strip() for k in _FILTER_KEYS
               if str(args.get(k) or "").strip()}
    return channel, action, url, query, limit, backend, options


async def _execute(argv: list[str], timeout: float,
                   fallback_channel: str, fallback_action: str) -> str:
    """执行一次调用并把统一信封渲染成文本；失败一律走 FAIL_PREFIX（I3）。"""
    try:
        raw, _code, timed_out = await _run_cli(argv, timeout + 5)
    except AgentReachNotFound as exc:
        return f"{FAIL_PREFIX}：{exc}"
    except Exception as exc:  # noqa: BLE001 - 子进程异常也要变成可读原因
        return f"{FAIL_PREFIX}：启动 agent-reach 异常 {type(exc).__name__}: {exc}"
    if timed_out:
        who = f"{fallback_channel} {fallback_action}".strip()
        return f"{FAIL_PREFIX}：{who or '读取'} 超时（>{timeout:g}s），请稍后再试"
    data = _parse_json(raw)
    if data is None:
        detail = (raw or "").strip()[:200]
        return f"{FAIL_PREFIX}：agent-reach 没有返回可解析结果（{detail or '空输出'}）"
    if not data.get("ok"):
        return _format_error(str(data.get("channel") or fallback_channel),
                             str(data.get("action") or fallback_action),
                             data.get("error") or {})
    return _format_items(str(data.get("channel") or fallback_channel),
                         str(data.get("action") or fallback_action), data)


async def _tool_agent_reach(args: dict, ctx: dict) -> str:
    """读外部平台：url=读链接（自动选渠道）；channel+action+query=站内动作。"""
    channel, action, url, query, limit, backend, options = _resolve_args(args or {})
    timeout = DEFAULT_TIMEOUT

    # 只给 url、没指定渠道/动作：交给 agent-reach 按链接自动选渠道。
    if url and not channel and not action:
        _parsed, error = await assert_public_url(url)
        if error:
            return f"参数校验失败：{error}"
        read_args = ["read", url, "--timeout", f"{timeout:g}"]
        if backend:
            read_args += ["--backend", backend]
        return await _execute(read_args, timeout, "", "read")

    if not channel:
        return (f"参数校验失败：请传 url（要读的链接）或 channel（平台名，"
                f"如 github / bilibili / youtube / v2ex / web）")

    # 显式指定了渠道/动作时，url 就是该动作的必填参数（target/query）的值，
    # 例如 bilibili subtitle + 视频链接；不能退回通用 read，否则拿不到字幕。
    target = query or url
    action = action or "search"
    if channel in _MANAGEMENT_WORDS:
        return (f"参数校验失败：{channel} 是 agent-reach 的管理命令，"
                "本工具只做只读查询；请传平台名（如 github / bilibili / xiaohongshu）")
    if target.startswith("-"):
        return "参数校验失败：关键词不能以 - 开头（会被当成命令行选项）"
    if url:
        _parsed, error = await assert_public_url(url)
        if error:
            return f"参数校验失败：{error}"

    try:
        catalog = await read_catalog()
    except AgentReachNotFound as exc:
        return f"{FAIL_PREFIX}：{exc}"
    except AgentReachBroken as exc:
        return f"{FAIL_PREFIX}：{exc}"
    except Exception as exc:  # noqa: BLE001
        return f"{FAIL_PREFIX}：读取渠道目录异常 {type(exc).__name__}: {exc}"

    if channel not in _channel_names(catalog):
        return (f"参数校验失败：没有「{channel}」这个渠道；"
                f"可用渠道：{', '.join(_channel_names(catalog))}")

    entry = _action_entry(catalog, channel, action)
    if entry is None:
        return (f"参数校验失败：{channel} 没有「{action}」这个动作；"
                f"可用动作：{', '.join(_action_names(catalog, channel))}")

    try:
        argv = _build_args(entry, channel=channel, action=action, query=target,
                           limit=limit, backend=backend, timeout=timeout,
                           options=options)
    except ValueError as exc:
        return f"参数校验失败：{exc}"

    return await _execute(argv, timeout, channel, action)
