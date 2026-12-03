import aiohttp
import asyncio
import json
import os
import re


# ---------- 联网搜索（Tavily） ----------
# 用于实时/外部信息（新闻、天气、股价、汇率、最新政策、百科），钉钉内部数据仍走钉钉工具。
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
TAVILY_BASE_URL = os.getenv("TAVILY_BASE_URL", "https://api.tavily.com").rstrip("/")
TAVILY_MAX_RESULTS = int(os.getenv("TAVILY_MAX_RESULTS", "5"))


async def _tool_search_web(args: dict, ctx: dict) -> str:
    """联网搜索（Tavily /search），返回摘要 + 带链接的结果条目"""
    query = str(args.get("query") or args.get("q") or "").strip()
    if not query:
        return "请提供要联网搜索的关键词"
    if not TAVILY_API_KEY:
        return "查询失败：联网搜索未配置（缺少 TAVILY_API_KEY），暂时无法联网查询"
    try:
        max_results = int(args.get("max_results") or TAVILY_MAX_RESULTS)
    except (TypeError, ValueError):
        max_results = TAVILY_MAX_RESULTS
    max_results = max(1, min(10, max_results))
    body = {
        "query": query,
        "search_depth": str(args.get("search_depth") or "basic"),
        "max_results": max_results,
        "include_answer": True,
        "include_raw_content": False,
    }
    days = args.get("days")
    if days not in (None, ""):
        try:
            body["topic"] = "news"
            body["days"] = int(days)
        except (TypeError, ValueError):
            pass
    headers = {
        "Authorization": f"Bearer {TAVILY_API_KEY}",
        "Content-Type": "application/json",
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
            async with session.post(f"{TAVILY_BASE_URL}/search", json=body, headers=headers) as resp:
                status = resp.status
                raw = await resp.text()
        if status == 401:
            return "查询失败：联网搜索鉴权失败（TAVILY_API_KEY 无效）"
        if status == 429:
            return "查询失败：联网搜索达到频率/额度上限，请稍后再试"
        if status >= 400:
            return f"查询失败：联网搜索 HTTP {status}：{raw[:150]}"
        data = json.loads(raw)
    except asyncio.TimeoutError:
        return "查询失败：联网搜索超时，请稍后再试"
    except Exception as e:
        return f"查询失败：联网搜索异常 {type(e).__name__}: {e}"
    results = data.get("results") or []
    answer = str(data.get("answer") or "").strip()
    if not results and not answer:
        return f"没有找到「{query}」的联网搜索结果"
    lines = [f"联网搜索「{query}」结果（来源 Tavily）："]
    if answer:
        lines.append(f"摘要：{answer}")
    for i, r in enumerate(results[:max_results], 1):
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or "").strip()
        url = str(r.get("url") or "").strip()
        content = re.sub(r"\s+", " ", str(r.get("content") or "")).strip()[:200]
        if not url:
            continue
        lines.append(f"{i}. [{title or url}]({url})")
        if content:
            lines.append(f"   {content}")
    return "\n".join(lines)[:4000]
