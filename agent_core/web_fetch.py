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
from urllib.parse import urljoin, urlparse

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
    # is_global 对组播（如 224.0.0.1）返回 True，但它不是可安全访问的公网单播地址。
    # 属性测试给出的反例：multicast / reserved 会被误放行。
    return (not addr.is_global or addr.is_multicast or addr.is_reserved)


_REDIRECT_STATUS = {301, 302, 303, 307, 308}


class _PublicResolver(aiohttp.abc.AbstractResolver):
    """DNS 解析时即校验地址，防 DNS rebinding。

    只在解析阶段校验 URL 不够：aiohttp 连接时会重新解析，攻击者可让第一次
    解析返回公网、真正连接时返回 127.0.0.1。这里把校验放进 resolver，并让
    aiohttp 使用我们返回的地址，保证「校验的地址 == 连接的地址」。
    解析结果里只要混入一个私网/保留地址就整体拒绝（宁可误杀不可放过）。
    """

    def __init__(self) -> None:
        self._base: aiohttp.abc.AbstractResolver | None = None

    def _resolver(self) -> aiohttp.abc.AbstractResolver:
        # DefaultResolver 构造时需要 running loop，延迟到 resolve 时创建。
        if self._base is None:
            self._base = aiohttp.resolver.DefaultResolver()
        return self._base

    async def resolve(self, host: str, port: int = 0,
                      family: socket.AddressFamily = socket.AF_INET):
        infos = await self._resolver().resolve(host, port, family)
        if any(_private_ip(str(info.get("host") or "")) for info in infos):
            raise OSError("域名解析到私网或保留地址，拒绝访问")
        return infos

    async def close(self) -> None:
        if self._base is not None:
            await self._base.close()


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
    # 只要解析结果里出现私网/保留地址就拒绝：混合结果（公网+内网）可能是
    # DNS rebinding 的前兆，不能只看「是否全部为私网」。
    if addrs and any(_private_ip(a) for a in addrs):
        return "", "域名解析到私网或保留地址，拒绝访问"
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


#: 「成段正文」的下限：一句话通常 40 字以上；导航、统计、推荐位标题都在这个长度以下。
_PARAGRAPH_MIN_CHARS = 40
#: 成段正文不足这两条之一，就认为抓到的是页面框架（页面壳），不是文章正文。
_THIN_CHARS = 400
_THIN_RATIO = 0.5


def content_shape(text: str) -> dict:
    """判断抓到的文本里有没有成段正文（页面壳 vs 文章）。

    只描述抓取结果自身的形态，不判断「这是哪个平台/该不该用哪个工具」——
    平台归属由 agent-reach 按 URL 路由，这里只回答「素材够不够写摘要」。
    """
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    prose = sum(len(line) for line in lines if len(line) >= _PARAGRAPH_MIN_CHARS)
    total = len(text or "")
    ratio = prose / total if total else 0.0
    return {
        "lines": len(lines),
        "prose_chars": prose,
        "prose_ratio": round(ratio, 3),
        "thin": prose < _THIN_CHARS or ratio < _THIN_RATIO,
    }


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


async def _open_public(session: aiohttp.ClientSession, url: str) -> tuple[aiohttp.ClientResponse, str]:
    """手动跟随重定向，每一跳都重新做 SSRF 校验（禁止跳转到内网）。"""
    current = url
    for _ in range(6):  # 最多跟随 5 次跳转
        _, error = await assert_public_url(current)
        if error:
            raise ValueError(error)
        resp = await session.get(
            current, headers={"User-Agent": UA}, allow_redirects=False)
        if resp.status not in _REDIRECT_STATUS:
            return resp, current
        location = resp.headers.get("Location")
        resp.release()
        if not location:
            raise ValueError("重定向响应缺少 Location")
        current = urljoin(current, location)
    raise ValueError("重定向次数过多")


async def fetch_url(url: str) -> dict:
    """抓取公开网页正文，返回结构化结果。"""
    _, error = await assert_public_url(url)
    if error:
        return {"ok": False, "url": url, "title": "", "text": "",
                "chars": 0, "status": 0, "error": error}
    timeout = aiohttp.ClientTimeout(total=TIMEOUT_SEC, sock_read=TIMEOUT_SEC)
    connector = aiohttp.TCPConnector(resolver=_PublicResolver())
    try:
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            resp, final_url = await _open_public(session, url)
            try:
                data = await resp.read()
                if len(data) > MAX_BYTES:
                    data = data[:MAX_BYTES]
                html = _decode_body(data, resp.headers.get("Content-Type", ""))
                text = extract_text(html)
                title = extract_title(html)
                status = int(resp.status)
            finally:
                resp.release()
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
    shape = content_shape(text)
    return {"ok": True, "url": url, "final_url": final_url, "title": title,
            "text": text, "chars": len(text), "status": status, "error": "",
            "thin": shape["thin"], "prose_chars": shape["prose_chars"],
            "prose_ratio": shape["prose_ratio"]}
