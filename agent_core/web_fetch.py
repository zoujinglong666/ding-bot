# -*- coding: utf-8 -*-
"""直接抓取公开网页正文，供 URL 摘要使用。

设计原则：
- 只读 http/https，禁止私网/回环地址（SSRF 防护）
- 不依赖 bs4，标准库 HTMLParser 提取正文
- 控制响应体大小与超时，失败返回结构化 error，不抛到主链
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import aiohttp

MAX_BYTES = 3 * 1024 * 1024
MAX_TEXT_CHARS = 30000
TIMEOUT_SEC = 20
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_SKIP_TAGS = {"script", "style", "noscript", "svg", "form", "nav", "header", "footer"}
_BLOCK_TAGS = {"p", "div", "article", "section", "h1", "h2", "h3", "h4",
               "li", "td", "tr", "br", "blockquote"}
_NOISE_RE = re.compile(
    r"登录|注册|版权所有|ICP备|返回顶部|扫描二维码|分享到|免责声明|上一篇|下一篇")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
        elif tag in _BLOCK_TAGS and not self.skip_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif tag in _BLOCK_TAGS and not self.skip_depth:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.parts.append(data)


def _private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return not addr.is_global


async def assert_public_url(url: str) -> tuple[str, str]:
    """返回 (parse, error)，error 非空表示拒绝访问。"""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return "", "URL 格式不合法"
    if parsed.scheme.lower() not in {"http", "https"}:
        return "", "只支持 http/https 链接"
    host = (parsed.hostname or "").lower()
    if not host:
        return "", "URL 缺少主机名"
    try:
        literal = ipaddress.ip_address(host)
        if _private_ip(str(literal)):
            return "", "不允许访问私网或本机地址"
        return parsed, ""
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except OSError:
        return parsed, ""  # DNS 失败交给 aiohttp 报具体错误
    addrs = {info[4][0] for info in infos}
    if addrs and all(_private_ip(a) for a in addrs):
        return "", "域名解析到私网地址，拒绝访问"
    return parsed, ""


def extract_text(html: str) -> str:
    """从 HTML 中提取可读正文；失败时返回空串。"""
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        return ""
    lines: list[str] = []
    seen: set[str] = set()
    for raw in "".join(parser.parts).splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if len(line) < 4 or _NOISE_RE.search(line):
            continue
        if line in seen:
            continue
        seen.add(line)
        lines.append(line)
    return "\n".join(lines)[:MAX_TEXT_CHARS]


def extract_title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:200] if m else ""


def _decode_body(data: bytes, content_type: str) -> str:
    charset = ""
    m = re.search(r"charset\s*=\s*['\"]?([\w-]+)", content_type or "", re.I)
    if m:
        charset = m.group(1)
    if not charset:
        m = re.search(
            rb"<meta[^>]+charset\s*=\s*['\"]?([\w-]+)", data[:2048], re.I)
        if m:
            charset = m.group(1).decode("ascii", "ignore")
    for enc in (charset, "utf-8", "gb18030", "gbk"):
        if not enc:
            continue
        try:
            return data.decode(enc, errors="replace")
        except LookupError:
            continue
    return data.decode("utf-8", errors="replace")


async def fetch_url(url: str) -> dict:
    """抓取公开网页正文，返回结构化结果。"""
    _, error = await assert_public_url(url)
    if error:
        return {"ok": False, "url": url, "title": "", "text": "",
                "chars": 0, "status": 0, "error": error}
    timeout = aiohttp.ClientTimeout(total=TIMEOUT_SEC, sock_read=TIMEOUT_SEC)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                    url, headers={"User-Agent": UA},
                    allow_redirects=True, max_redirects=5) as resp:
                data = await resp.read()
                if len(data) > MAX_BYTES:
                    data = data[:MAX_BYTES]
                html = _decode_body(data, resp.headers.get("Content-Type", ""))
                text = extract_text(html)
                title = extract_title(html)
                status = int(resp.status)
                final_url = str(resp.url)
    except Exception as exc:
        return {"ok": False, "url": url, "title": "", "text": "",
                "chars": 0, "status": 0,
                "error": f"{type(exc).__name__}: {exc}"[:300]}
    if status >= 400:
        return {"ok": False, "url": url, "title": title, "text": "",
                "chars": 0, "status": status, "error": f"HTTP {status}"}
    if len(text) < 80:
        return {"ok": False, "url": url, "title": title, "text": text,
                "chars": len(text), "status": status,
                "error": "网页正文过短或为动态渲染页面"}
    return {"ok": True, "url": url, "final_url": final_url, "title": title,
            "text": text, "chars": len(text), "status": status, "error": ""}
