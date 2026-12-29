import json
import os
import re

# 问法判定只有一份，在快路径门禁层：guard_product_link 的准入判断与这里的
# 命中判断共用同一语义判定，不各写一份。
from app.agent_core.fast_path_guards import is_product_link_request


# ==================== 产品链接目录（蓝湖 / 设计稿 / 原型等） ====================
# 每个产品对应一组链接，管理员可在群里用「产品链接 产品名 https://...」新增，
# 群友直接问「XX 的蓝湖链接」即可秒回，不走模型。
PRODUCT_LINKS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "product_links.json")
_product_links_cache: dict | None = None
_product_links_mtime: float | None = None
LINK_KIND_LABELS = {"lanhu": "蓝湖", "link": "链接"}


def _load_product_links() -> dict:
    """按文件 mtime 热加载：管理员改完 JSON 无需重启机器人"""
    global _product_links_cache, _product_links_mtime
    try:
        mtime = os.path.getmtime(PRODUCT_LINKS_FILE)
    except OSError:
        if _product_links_cache is None:
            _product_links_cache = {}
        _product_links_mtime = None
        return _product_links_cache
    if _product_links_cache is not None and mtime == _product_links_mtime:
        return _product_links_cache
    try:
        with open(PRODUCT_LINKS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        _product_links_cache = data if isinstance(data, dict) else {}
        print(f"[PRODUCT] 已加载 {len(_product_links_cache)} 个产品链接")
    except (OSError, ValueError) as e:
        # 文件改坏时继续用上一版，避免线上查询直接挂掉
        print(f"[PRODUCT] 读取失败，继续使用上一版: {e}")
        if _product_links_cache is None:
            _product_links_cache = {}
    _product_links_mtime = mtime
    return _product_links_cache


def _save_product_links(data: dict) -> None:
    global _product_links_cache, _product_links_mtime
    tmp = PRODUCT_LINKS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PRODUCT_LINKS_FILE)
    _product_links_cache = data
    try:
        _product_links_mtime = os.path.getmtime(PRODUCT_LINKS_FILE)
    except OSError:
        _product_links_mtime = None


def _norm_product(s: str) -> str:
    return re.sub(r"[\s\-_/（）()【】\[\]·]+", "", str(s or "")).lower()


def _find_product(text: str) -> tuple[str | None, dict | None]:
    """按产品名/别名做最长匹配，避免「采购」误命中「采购计划」等短词"""
    qn = _norm_product(text)
    if not qn:
        return None, None
    best: tuple[int, str, dict] | None = None
    for name, info in _load_product_links().items():
        if not isinstance(info, dict):
            continue
        for alias in [name] + [str(a) for a in (info.get("aliases") or [])]:
            na = _norm_product(alias)
            if na and na in qn and (best is None or len(na) > best[0]):
                best = (len(na), name, info)
    return (best[1], best[2]) if best else (None, None)


def _extract_url(text: str) -> str:
    m = re.search(r"https?://[^\s\)\]】>]+", text or "")
    return m.group(0).rstrip("，。,.;；") if m else ""


def _render_product_links(name: str, info: dict) -> str:
    lines = []
    for key, url in info.items():
        if key == "aliases" or not isinstance(url, str) or not url.startswith("http"):
            continue
        lines.append(f"- {LINK_KIND_LABELS.get(key, '链接')}：{url}")
    if not lines:
        return f"「{name}」还没有配置产品链接。"
    return f"「{name}」的产品链接：\n" + "\n".join(lines)


async def maybe_answer_product_link(chat_id: str, sender: str, question: str,
                                    sender_id: str, admin: bool) -> str | None:
    """产品链接查询/列表/新增；命中返回答案文本，未命中返回 None"""
    q = (question or "").strip()
    if not q:
        return None
    if not is_product_link_request(q):
        return None
    url = _extract_url(q)
    if url:
        if not admin:
            return "配置产品链接需要管理员权限～"
        name = re.sub(re.escape(url), " ", q)
        name = re.sub(r"(请|帮我|帮忙|记住|记一下|记下来|设置|添加|记录|配置|更新|产品链接|蓝湖链接|蓝湖|"
                      r"设计稿|原型|链接|是|为|的|：|:|-|—|，|,|。)", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        if not name:
            return "请按这个格式发我：产品链接 示例产品 https://lanhuapp.com/..."
        kind = "lanhu" if "lanhu" in url.lower() else "link"
        data = _load_product_links()
        info = dict(data.get(name) or {}) if isinstance(data.get(name), dict) else {}
        info[kind] = url
        data[name] = info
        try:
            _save_product_links(data)
        except OSError as e:
            print(f"[PRODUCT] 保存失败: {e}")
            return "产品链接保存失败，请稍后再试～"
        print(f"[PRODUCT] 已保存 {name} -> {kind}")
        return (f"已记录「{name}」的产品链接：\n"
                f"- {LINK_KIND_LABELS.get(kind, '链接')}：{url}")
    name, info = _find_product(q)
    if name and info is not None:
        return _render_product_links(name, info)
    data = _load_product_links()
    if not data:
        return "还没有配置任何产品链接。管理员可以按「产品链接 产品名 https://...」添加。"
    names = "、".join(list(data)[:20])
    return f"已配置产品链接的产品有：{names}\n可以问「XX 的蓝湖链接」或「产品链接 XX」。"


def configured_urls() -> set[str]:
    """已配置产品链接 URL 集合（reply_qc 链接来源校验的合法来源之一）。"""
    out: set[str] = set()
    for info in _load_product_links().values():
        if not isinstance(info, dict):
            continue
        for key, value in info.items():
            if key != "aliases" and isinstance(value, str) and value.startswith("http"):
                out.add(value.strip())
    return out


def product_links_prompt_block() -> str:
    """把已配置的产品链接注入提示词，保证换种问法也能答对"""
    data = _load_product_links()
    lines = []
    for name, info in data.items():
        if not isinstance(info, dict):
            continue
        urls = [f"{LINK_KIND_LABELS.get(k, '链接')}:{v}" for k, v in info.items()
                if k != "aliases" and isinstance(v, str) and v.startswith("http")]
        if urls:
            lines.append(f"- {name}：{'；'.join(urls)}")
    if not lines:
        return ""
    text = "\n".join(lines[:20])
    if len(text) > 1200:
        text = text[:1200] + "…"
    return ("\n【已配置的产品链接（管理员维护，只能原样引用，不得改写或编造其他链接）】\n"
            + text + "\n")
