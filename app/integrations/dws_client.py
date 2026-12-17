from collections import OrderedDict
import asyncio
import json
import os
import re
import shutil
import subprocess
import time

from app.config.group_config import DEFAULT_ROBOT_NAME, ROBOT_NAMES as _ROBOT_NAMES
import contextlib


# Windows：机器人以无控制台方式后台运行，子进程必须显式禁止新建控制台窗口，
# 否则每次执行 dws 命令都会弹出一个 DOS 窗口。
NO_WINDOW_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


class DwsNotFound(RuntimeError):
    pass


def find_dws() -> list[str]:
    node = shutil.which("node")
    js = os.path.join(
        os.environ.get("APPDATA", ""), "npm", "node_modules",
        "dingtalk-workspace-cli", "bin", "dws.js",
    )
    if node and os.path.exists(js):
        return [node, js]
    cmd = shutil.which("dws")
    if cmd:
        return [cmd]
    raise DwsNotFound("未找到 dws CLI，请先 npm install -g dingtalk-workspace-cli")


class TTLLRUCache:
    """进程内 LRU + TTL 缓存（上限 500 条，[CACHE] 日志可观测）

    TTL 用 time.monotonic()：墙上时钟被 NTP 回拨或手动改时间时，
    用 time.time() 会让已过期条目继续存活或让未过期条目提前失效。
    """

    def __init__(self, maxsize: int = 500):
        self._data: OrderedDict = OrderedDict()  # key -> (过期单调时间戳, 值)
        self._maxsize = maxsize
        self.hits = 0
        self.misses = 0

    def get(self, key):
        item = self._data.get(key)
        if item is None:
            self.misses += 1
            return None
        expire, value = item
        if expire < time.monotonic():
            del self._data[key]
            self.misses += 1
            return None
        self._data.move_to_end(key)
        self.hits += 1
        return value

    def set(self, key, value, ttl: int):
        self._data[key] = (time.monotonic() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._maxsize:
            self._data.popitem(last=False)

    def clear(self) -> None:
        """清空缓存（回放/测试需要从「冷启动」状态重跑同一回合）。"""
        self._data.clear()
        self.hits = 0
        self.misses = 0

    def stats(self) -> str:
        total = self.hits + self.misses
        rate = f"{self.hits / total * 100:.0f}%" if total else "0%"
        return f"[CACHE] hits={self.hits} misses={self.misses} 命中率={rate} size={len(self._data)}"


CACHE = TTLLRUCache(int(os.getenv("CACHE_MAXSIZE", "500")))


async def _kill_proc(proc) -> None:
    """安全回收子进程：先 kill 再 wait，避免僵尸进程/句柄泄漏"""
    if proc is None:
        return
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
    with contextlib.suppress(Exception):
        await proc.wait()


async def _cancel_task(task) -> None:
    """取消并回收后台任务，吞掉取消异常"""
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(BaseException):
        await task


async def run_dws(args: list[str], timeout: int = 60, stdin_text: str | None = None) -> str:
    """执行 dws 命令，返回 stdout 文本（stdout 为空时回退 stderr 里的结构化错误）；超时/取消均回收进程

    stdin_text 非空时写入子进程 stdin（配合 dws --body-stdin 使用）：
    长文本走 Windows 命令行参数会被 32K 上限和换行符切割破坏，必须走 stdin。
    """
    proc = await asyncio.create_subprocess_exec(
        *find_dws(), *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else None,
        creationflags=NO_WINDOW_FLAGS,
    )
    try:
        input_bytes = stdin_text.encode("utf-8") if stdin_text is not None else None
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(input=input_bytes), timeout=timeout)
    except TimeoutError:
        await _kill_proc(proc)
        return ""
    except asyncio.CancelledError:
        await _kill_proc(proc)
        raise
    except Exception:
        await _kill_proc(proc)
        raise
    out = _decode(stdout)
    if not out.strip():
        out = _decode(stderr)
    return out


def _decode(raw: bytes) -> str:
    """优先 UTF-8，失败回退 GBK（Windows 中文控制台输出），避免整段变问号。"""
    if not raw:
        return ""
    for enc in ("utf-8", "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


async def run_dws_json(args: list[str], timeout: int = 60) -> dict | None:
    raw = await run_dws(args, timeout)
    raw = raw.strip()
    if not raw.startswith("{"):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


# ---------- 输出脱敏（PRD §5.10） ----------
# 前后排除字母/数字/斜杠，避免把 URL、文档 nodeId 中的数字段误判为手机号
PHONE_RE = re.compile(r"(?<![A-Za-z0-9_/])(1[3-9]\d{9})(?![A-Za-z0-9_/])")
EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-]{1,4})[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
IDCARD_RE = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)")
# 回复里若复述了历史消息中的 @机器人别名，钉钉事件流会当成新一轮 @ 再次触发机器人，
# 形成自触发循环。出站统一去掉 @ 符号（保留名字，语义不变）。
_MENTION_NAMES = sorted((_ROBOT_NAMES or [DEFAULT_ROBOT_NAME]), key=len, reverse=True)
ROBOT_MENTION_RE = re.compile(
    r"@(?:" + "|".join(re.escape(n) for n in _MENTION_NAMES if n) + r")", re.I)


def mask_sensitive(text: str) -> str:
    """回复出口统一扫描：手机号/邮箱/身份证中间位打码 + 去机器人类 mention 防自触发"""
    text = PHONE_RE.sub(lambda m: m.group(1)[:3] + "****" + m.group(1)[7:], text)
    text = EMAIL_RE.sub(lambda m: m.group(1)[:2] + "****@" + m.group(2), text)
    text = IDCARD_RE.sub(lambda m: m.group(1) + "********" + m.group(2), text)
    text = ROBOT_MENTION_RE.sub(lambda m: m.group(0)[1:], text)
    return text


def _strip_highlight(text: str) -> str:
    """去掉通讯录搜索返回的 <red>高亮</red> 标签"""
    return re.sub(r"</?red>", "", str(text or "")).strip()


def _pick(d: dict, *keys):
    """从 dict 按优先级取第一个非空字段"""
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return ""


def _find_lists(obj):
    """递归找出 JSON 里所有「dict 列表」（兼容 dws 各命令返回结构差异）"""
    out = []
    if isinstance(obj, list):
        if obj and isinstance(obj[0], dict):
            out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_find_lists(v))
    return out


def _remaining(deadline: float | None) -> float:
    """距离 deadline 的剩余秒数；None 表示不限"""
    if deadline is None:
        return float("inf")
    return max(0.0, deadline - time.monotonic())


def _stderr_summary(lines: list[str]) -> str:
    """从 dws stderr 里挑最有诊断价值的一行，避免只看到 Retryable: false"""
    for ln in lines:
        low = ln.lower()
        if ("access is denied" in low or "error" in low or "denied" in low
                or "permission" in low or "失败" in ln):
            return ln[:300]
    return (lines[-1] if lines else "")[:300]


def _dws_sandbox_hint(lines: list[str]) -> str:
    """dws 状态目录被沙箱拒绝写入时，给出可执行的修复提示"""
    text = "\n".join(lines)
    if "Access is denied" in text and ".dws" in text:
        return ("\n[提示] 当前进程无权写入 dws 状态目录 "
                + os.path.expanduser("~/.dws")
                + "。请把该目录加入 Trae 沙箱可写目录，或以非沙箱方式启动服务。")
    return ""


def _current_dt():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=8)))


def _now_str() -> str:
    """当前北京时间，供提示词注入，避免模型把往年当今年"""
    now = _current_dt()
    return (f"{now.year}年{now.month}月{now.day}日"
            f"（周{'一二三四五六日'[now.weekday()]}，北京时间）")


def same_group(a: str, b: str) -> bool:
    """判断两个会话 ID 是否同群（兼容完整 cid 与事件流尾部短 ID）"""
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b:
        return False
    if min(len(a), len(b)) < 6:  # 过短的后缀不做模糊匹配，避免误判
        return a == b
    return a == b or a.endswith(b) or b.endswith(a)
