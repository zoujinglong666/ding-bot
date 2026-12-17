import json
import os
import re
import time
from app.integrations.dws_client import (
    CACHE, run_dws, run_dws_json,
)


async def _doc_find_once(query: str, timeout: int = 20) -> list[dict]:
    """云文档全局搜索（doc +find-doc）：能搜到钉盘/wiki 之外的「我的文档」与团队文档"""
    print(f"[TOOL] 云文档搜索: {query}")
    data = await run_dws_json(
        ["doc", "+find-doc", "--query", query, "--limit", "10", "-f", "json"],
        timeout=timeout)
    if not data or data.get("error"):
        return []
    docs = data.get("documents") or ((data.get("data") or {}).get("documents")) or []
    out, seen = [], set()
    for d in docs:
        if not isinstance(d, dict):
            continue
        title = d.get("title") or d.get("name")
        token = d.get("token") or d.get("nodeId")
        url = d.get("url") or (
            f"https://alidocs.dingtalk.com/i/nodes/{token}" if token else "")
        if not title or not url or url in seen:
            continue
        seen.add(url)
        out.append({"name": title, "nodeId": token, "url": url,
                    "type": d.get("type") or "doc"})
    return out


async def _drive_search_once(query: str, timeout: int = 25) -> list[dict] | None:
    """单次钉盘搜索：None=调用失败/超时（不可当成“没搜到”），[]=真的没结果"""
    raw = await run_dws(
        ["drive", "+search", "--query", query, "--limit", "10",
         "--page-all", "--max-pages", "2", "--max-items", "30", "--format", "json"],
        timeout=timeout)
    raw = raw.strip()
    if not raw:
        return None
    if not raw.startswith("{"):
        return None
    try:
        data = json.loads(raw).get("data") or {}
    except json.JSONDecodeError:
        return None
    return data.get("files") or []


async def _wiki_spaces() -> list[dict]:
    """可访问的知识库列表（10min 缓存）+ .env WIKI_EXTRA_SPACES 手工补充
    （「与我共享」类空间 API space-list 搜不到，需把 workspaceId 配进 .env）"""
    ck = ("wiki_spaces",)
    cached = CACHE.get(ck)
    if cached is not None:
        return cached
    data = await run_dws_json(["wiki", "+space-list", "-f", "json"], timeout=20)
    if data is None:
        return []  # 失败不缓存空列表，否则 10 分钟内都搜不到知识库
    spaces = ((data or {}).get("data") or {}).get("spaces") or []
    known = {s.get("workspaceId") for s in spaces}
    for ws in [w.strip() for w in os.getenv("WIKI_EXTRA_SPACES", "").replace("；", ";").split(";") if w.strip()]:
        if ws not in known:
            spaces.append({"workspaceId": ws, "name": f"补充空间{ws[-6:]}"})
    CACHE.set(ck, spaces, 600)
    return spaces


async def _wiki_search_once(query: str) -> list[dict]:
    """知识库节点搜索兜底：遍历可访问空间（补充空间优先，总数 ≤2，有界翻页）"""
    out: dict[str, dict] = {}
    spaces = sorted(
        await _wiki_spaces(),
        key=lambda s: 0 if str(s.get("name", "")).startswith("补充空间") else 1,
    )[:2]
    for sp in spaces:
        ws = sp.get("workspaceId") or sp.get("spaceId")
        if not ws:
            continue
        print(f"[TOOL] wiki 兜底搜索: {sp.get('name', '')} / {query}")
        data = await run_dws_json(
            ["wiki", "+node-search", "--workspace", ws, "--query", query,
             "--page-all", "--max-items", "20", "-f", "json"], timeout=25)
        for n in ((data or {}).get("data") or {}).get("nodes") or []:
            nid = n.get("nodeId")
            if nid and n.get("name"):
                out[nid] = n  # QC-去重
    return list(out.values())


async def _recent_files(limit: int = 100) -> list[dict]:
    """最近访问/编辑文件（2min 缓存）。

    全局搜索 UI 能搜到、但 doc +find-doc / drive +search 搜不到的文件，
    经常出现在最近文件列表里，作为最后兜底。
    """
    ck = ("drive_recent",)
    cached = CACHE.get(ck)
    if cached is not None:
        return cached
    data = await run_dws_json(
        ["drive", "+recent", "--page-all", "--max-items", str(limit), "-f", "json"],
        timeout=20)
    if data is None:
        return []
    items = data.get("items") or ((data.get("data") or {}).get("items")) or []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        node = str(item.get("nodeId") or "").strip()
        if not name or not node:
            continue
        out.append({"name": name, "nodeId": node,
                    "url": item.get("docUrl") or
                    f"https://alidocs.dingtalk.com/i/nodes/{node}",
                    "accessTime": item.get("accessTime") or ""})
    CACHE.set(ck, out, 120)
    return out


def _recent_match(name: str, query: str) -> bool:
    """文件名与查询词有直接词面重叠才命中，避免把随机最近文件当用户答案。"""
    q = str(query or "").strip().lower()
    text = str(name or "").lower()
    if not q or not text:
        return False
    tokens = [t for t in re.split(r"[-\s，,。；;：:、（）()【】\[\]「」]+", q) if len(t) >= 2]
    for token in tokens or [q]:
        if token in text:
            return True
    q_grams = {q[i:i + 2] for i in range(len(q) - 1)}
    n_grams = {text[i:i + 2] for i in range(len(text) - 1)}
    return len(q_grams & n_grams) >= 2


async def dws_drive_search(query: str) -> str:
    """调用 dws 搜索钉盘文档；整句搜不到时自动拆词降级重试（带 10min 缓存，PRD §5.9）"""
    ckey = ("drive", query.strip().lower())
    cached = CACHE.get(ckey)
    if cached is not None:
        print(f"[CACHE] hit search_drive: {query[:30]}")
        return cached
    # 云文档全局搜索优先：钉盘 +search 搜不到「我的文档/团队文档」里的文件
    doc_files = await _doc_find_once(query, timeout=20)
    if doc_files:
        lines = [
            f"- [{d.get('name', '未命名')}]({d.get('url')})（来源: 云文档）"
            for d in doc_files[:8]
        ]
        result = f"找到以下文档（搜索词: {query}）：\n" + "\n".join(lines)
        CACHE.set(ckey, result, 600)
        return result
    files: dict[str, dict] = {}
    # 候选词：原句 + 按分隔符拆出的关键词（按长度倒序，逐个尝试；最多 3 次控制总耗时）
    tokens = [
        t for t in re.split(r"[-\s，,。；;：:、（）()【】\[\]「」]+", query)
        if len(t) >= 2
    ]
    tokens.sort(key=len, reverse=True)
    candidates = [query] + [t for t in tokens if t != query]
    started = time.monotonic()
    attempts = failed = 0
    for idx, q in enumerate(candidates[:3], 1):
        attempts += 1
        print(f"[TOOL] search_drive 第{idx}次尝试: {q}")
        found = await _drive_search_once(q, timeout=25)
        if found is None:
            failed += 1
            continue
        for f in found:
            nid = f.get("nodeId")
            if nid:
                files[nid] = f  # QC-去重：按 nodeId 合并拆词结果
    if not files:
        # 知识库兜底：钉盘搜不到时搜可访问的 wiki 空间（剩余时间不足则跳过）
        wiki_files = await _wiki_search_once(query) if time.monotonic() - started < 40 else []
        if wiki_files:
            lines = [
                f"- [{n.get('name', '未命名')}](https://alidocs.dingtalk.com/i/nodes/{n.get('nodeId', '')})"
                f"（来源: 知识库）"
                for n in list(wiki_files)[:8]
            ]
            result = f"钉盘未搜到，知识库里找到以下文档（搜索词: {query}）：\n" + "\n".join(lines)
            CACHE.set(ckey, result, 600)
            return result
        # 最后兜底：最近访问/编辑列表里按文件名匹配。
        # 全局搜索 UI 能找到、但搜索 API 漏掉的表格类文件常在这里。
        recent = [f for f in await _recent_files()
                  if _recent_match(f.get("name") or "", query)]
        if recent:
            lines = [
                f"- [{f['name']}]({f['url']})（来源: 最近文件"
                f"{'，' + f['accessTime'][:16] if f.get('accessTime') else ''}）"
                for f in recent[:8]
            ]
            result = f"搜索接口未命中，但从最近文件里按名称找到（搜索词: {query}）：\n" + "\n".join(lines)
            CACHE.set(ckey, result, 300)
            return result
        if failed == attempts:
            # 全部尝试都失败（超时/无权限），不能当成“没搜到”缓存 10 分钟
            return "文档搜索失败（接口超时或无权限），请稍后再试"
        result = f"用「{query}」及其关键词组合搜索钉盘、知识库与最近文件均未找到相关文档"
        CACHE.set(ckey, result, 600)
        return result
    # QC-结构：真实文件名 + 真实 nodeId 链接，截断 Top8
    lines = [
        f"- [{f.get('name', '未命名')}](https://alidocs.dingtalk.com/i/nodes/{f.get('nodeId', '')})"
        f"（类型: {f.get('type', 'file')}）"
        for f in list(files.values())[:8]
    ]
    result = f"找到以下文档（搜索词: {query}）：\n" + "\n".join(lines)
    CACHE.set(ckey, result, 600)
    return result


async def _tool_search_drive(args: dict, ctx: dict) -> str:
    return await dws_drive_search(args["query"])


async def _tool_read_doc(args: dict, ctx: dict) -> str:
    """F7 读文档：doc read 成功返回 {markdown,title,...} 信封（QC：错误识别 + 非空 + 截断 6000 字）"""
    raw = (await run_dws(["doc", "read", "--node", args["node"]], timeout=90)).strip()
    if raw.startswith("{"):
        try:
            j = json.loads(raw)
        except json.JSONDecodeError:
            j = None
        if j is not None:
            err_obj = j.get("error")
            if j.get("success") is False or (isinstance(err_obj, dict) and err_obj):
                err = str(err_obj.get("message", ""))[:150] if isinstance(err_obj, dict) else ""
                return f"文档读取失败：{err or '可能无权限或 nodeId 无效'}。可先用 search_drive 搜一次确认文档存在"
            md = j.get("markdown") or ""
            title = j.get("title") or ""
            raw = (f"[文档: {title}]\n{md}" if title else md)
    if not raw:
        return "文档读取失败：可能无权限或 nodeId 无效。可先用 search_drive 搜一次确认文档存在"
    if len(raw) > 6000:
        raw = raw[:6000] + "\n…（内容过长已截断，请基于以上内容做摘要）"
    return f"文档内容（markdown）：\n{raw}"
