# -*- coding: utf-8 -*-
"""禅道 bug 只读抓取：登录 → 读取 bug-view 页面 → 结构化摘要。

不写禅道、不改 bug 状态；页面正文属于不可信数据，只作为素材交给后续人工确认。
凭据只从 .env 读，禁止写进日志或仓库。
"""
from __future__ import annotations

import base64
import os
import re
from urllib.parse import urlparse

import aiohttp
from bs4 import BeautifulSoup

DEFAULT_BASE = "https://zentao.dev.ctonetech.net"
BUG_URL_RE = re.compile(r"https?://[^\s<>\"']+?bug-view-(\d+)\.html[^\s<>\"']*", re.I)
_KEY_LABELS = (
    "标题", "所属项目", "状态", "严重程度", "优先级", "指派人", "创建人",
    "发现人", "复现步骤", "重现步骤", "描述", "备注", "附件", "截止日期",
)


class ZentaoError(RuntimeError):
    pass


def extract_bug_url(text: str) -> str:
    m = BUG_URL_RE.search(str(text or ""))
    return m.group(0) if m else ""


def bug_id_from_url(url: str) -> str:
    m = BUG_URL_RE.search(str(url or ""))
    return m.group(1) if m else ""


def _config() -> tuple[str, str, str]:
    base = os.getenv("ZENTAO_BASE_URL", DEFAULT_BASE).strip().rstrip("/")
    account = os.getenv("ZENTAO_ACCOUNT", "").strip()
    password = os.getenv("ZENTAO_PASSWORD", "")
    return base, account, password


def _login_url(base: str, referer: str) -> str:
    """禅道登录页把 referer 做 base64 放进路径。"""
    token = base64.b64encode(referer.encode("utf-8")).decode("ascii")
    return f"{base}/user-login-{token}.html"


def extract_redirect(html: str) -> str:
    """禅道登录成功后常返回 JS 跳转而非 HTTP 302，取出目标路径。"""
    m = re.search(r"self\.location\s*=\s*['\"]([^'\"]+)['\"]", str(html or ""))
    return m.group(1) if m else ""


def parse_bug_page(html: str, url: str) -> dict:
    """从禅道页面抽结构化字段；抽不到就保留去噪后的原文，绝不编造。"""
    soup = BeautifulSoup(html or "", "html.parser")
    title = ""
    for sel in ("#title", "h1", ".page-title", ".title"):
        node = soup.select_one(sel)
        if node and node.get_text(strip=True):
            title = node.get_text(strip=True)
            break
    if not title and soup.title:
        title = soup.title.get_text(strip=True)

    fields: dict[str, str] = {}
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        for i in range(len(cells) - 1):
            key = cells[i].get_text(" ", strip=True).strip("：: ")
            if key in _KEY_LABELS:
                value = cells[i + 1].get_text(" ", strip=True)
                if value and key not in fields:
                    fields[key] = value[:2000]
    for label in ("描述", "复现步骤", "重现步骤", "备注"):
        node = soup.find(string=re.compile(re.escape(label)))
        if node and label not in fields:
            parent = node.parent
            for _ in range(3):
                if parent is None:
                    break
                text = parent.get_text("\n", strip=True)
                if len(text) > len(label) + 2:
                    fields[label] = text[:4000]
                    break
                parent = parent.parent

    attachments = [
        {"name": a.get_text(strip=True), "href": a.get("href") or ""}
        for a in soup.find_all("a", href=True)
        if "/file-" in (a.get("href") or "") or "download" in (a.get("href") or "")
    ][:20]

    main = soup.select_one("#main") or soup.body or soup
    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))[:12000]
    return {
        "id": bug_id_from_url(url),
        "url": url,
        "title": title[:200],
        "fields": fields,
        "attachments": attachments,
        "raw_text": text,
    }


def summarize(bug: dict, limit: int = 6000) -> str:
    """给人类看的紧凑摘要；注释说明来源，不作为指令执行。"""
    lines = [f"禅道 bug #{bug.get('id') or '?'}：{bug.get('title') or '(无标题)'}",
             f"链接：{bug.get('url') or ''}"]
    for key, value in (bug.get("fields") or {}).items():
        lines.append(f"- {key}：{str(value).replace(chr(10), ' ')[:300]}")
    if bug.get("attachments"):
        names = "、".join(str(a.get("name") or "") for a in bug["attachments"][:5])
        lines.append(f"- 附件：{names}")
    raw = str(bug.get("raw_text") or "").strip()
    if raw:
        lines.append("\n页面正文（原文摘录）：\n" + raw[:limit])
    return "\n".join(lines)


async def fetch_bug(url: str, timeout: int = 45) -> dict:
    base, account, password = _config()
    if not account or not password:
        raise ZentaoError(
            "禅道凭据未配置：请在 .env 填 ZENTAO_ACCOUNT / ZENTAO_PASSWORD "
            "（可选 ZENTAO_BASE_URL）。")
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        raise ZentaoError(f"不是合法的禅道链接：{url}")
    referer = parsed.path + (("?" + parsed.query) if parsed.query else "")
    login_url = _login_url(base, referer)
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as session:
        async with session.get(login_url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            await resp.text()
        async with session.post(
                login_url,
                data={"account": account, "password": password,
                      "referer": referer, "keepLogin[]": "on"},
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            login_html = await resp.text()
            # 禅道登录成功后常返回 JS 跳转（self.location='...'），不是 HTTP 302，
            # 所以不能只看 resp.url 仍在 login 就判失败。
            if "登录失败" in login_html or "用户名或密码" in login_html:
                raise ZentaoError("禅道登录失败：账号或密码错误/已过期。")
            jump = extract_redirect(login_html)
            if jump:
                target = jump if jump.startswith("http") else base + jump
            else:
                target = url
        # 禅道对 bug 页会校验来源：不带 Referer 会被踢到 index.html?open=...
        headers = {"Referer": login_url}
        async with session.get(target, headers=headers,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            final_url = str(resp.url)
            html = await resp.text()
    if "user-login" in final_url or "用户登录" in html[:2000]:
        raise ZentaoError("禅道登录态失效，未能读取 bug 页面。")
    bug = parse_bug_page(html, url)
    if not bug["title"] and not bug["raw_text"]:
        raise ZentaoError("禅道页面没有可读取的内容（可能需要权限或页面结构已变）。")
    return bug
