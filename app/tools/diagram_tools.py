# -*- coding: utf-8 -*-
"""通用图表渲染工具：把模型给出的结构化数据画成可发送的 PNG 图片。

设计约束：
- 不是某个问题的专用工具：输入是通用数据（树形 JSON/大纲、流程步骤、柱状数据），
  语义由模型决定，这里只负责排版、中文渲染、上传图床；
- 出站只返回 markdown 图片（`![标题](url)`），由统一 compose 阶段随文字一起发送；
- 失败带统一前缀「图表生成失败」，证据门禁会把它当作失败结果（不缓存、不当证据）。
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import textwrap
from typing import Any

import aiohttp

from app.tools.media_tools import rehost_bytes

FAIL_PREFIX = "图表生成失败"
MAX_NODES = 160
MAX_TREE_DEPTH = 6

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)

_PALETTE = (
    ("#E8F1FF", "#2F6FD6"),
    ("#E9F7EF", "#2E8B57"),
    ("#FFF4E5", "#C77700"),
    ("#F3EAFF", "#7A4FCB"),
    ("#E8F7FA", "#1B7E93"),
)

_BULLET_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)、])\s*")


def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    for path in _FONT_CANDIDATES:
        if not os.path.exists(path):
            continue
        if not bold and path.endswith("msyhbd.ttc"):
            continue
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


def _strip_fence(text: str) -> str:
    raw = str(text or "").strip()
    if "```" in raw:
        raw = raw.replace("```json", "```").replace("```JSON", "```")
        parts = raw.split("```")
        for part in parts:
            if part.strip():
                raw = part.strip()
                break
    return raw


def _as_label(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("label", "name", "title", "text", "value"):
            if value.get(key) not in (None, ""):
                return str(value[key]).strip()
        return json.dumps(value, ensure_ascii=False)[:80]
    return str(value if value is not None else "").strip()


def _node_from_raw(raw: Any) -> dict | None:
    if isinstance(raw, str):
        label = raw.strip()
        return {"label": label, "children": []} if label else None
    if not isinstance(raw, dict):
        return None
    label = _as_label(raw)
    if not label:
        label = _as_label(raw.get("id") or raw.get("deptId") or "")
    if not label:
        return None
    details = []
    for key in ("desc", "detail", "subtitle", "meta", "manager", "负责人", "count", "人数"):
        val = raw.get(key)
        if val not in (None, ""):
            if key in ("count", "人数"):
                details.append(f"{val}人")
            elif key == "manager":
                details.append(f"负责人：{val}")
            elif key == "负责人":
                details.append(f"负责人：{val}")
            else:
                details.append(str(val))
    for key in ("members", "people", "users"):
        val = raw.get(key)
        if isinstance(val, list):
            details.append(f"成员 {len(val)} 人")
    children_raw = None
    for key in ("children", "nodes", "items", "sub", "subDepartments", "departments"):
        if isinstance(raw.get(key), list):
            children_raw = raw[key]
            break
    children = []
    if isinstance(children_raw, list):
        for item in children_raw:
            node = _node_from_raw(item)
            if node:
                children.append(node)
    label_text = label if not details else f"{label}\n" + " · ".join(details[:2])
    return {"label": label_text, "children": children}


def _parse_outline_tree(text: str, title: str = "") -> dict | None:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    entries: list[tuple[int, str]] = []
    prev_indent = 0
    prev_level = 0
    for ln in lines:
        if ln.strip().startswith("```"):
            continue
        expanded = ln.replace("\t", "  ")
        indent = len(expanded) - len(expanded.lstrip(" "))
        body = _BULLET_RE.sub("", expanded.strip()).strip()
        if not body:
            continue
        if indent > prev_indent:
            level = prev_level + 1
        elif indent == prev_indent:
            level = prev_level
        else:
            level = max(0, prev_level - 1)
        entries.append((level, body))
        prev_indent, prev_level = indent, level
    if not entries:
        return None
    root = {"label": title or "概览", "children": []}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for level, body in entries:
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else root
        node = {"label": body, "children": []}
        parent["children"].append(node)
        stack.append((level, node))
    return root


def parse_tree(data: Any, title: str = "") -> dict | None:
    """把 JSON / 缩进大纲 / 嵌套括号文本解析成统一树结构。"""
    if isinstance(data, dict):
        node = _node_from_raw(data)
        if not node:
            return None
        if not node["children"] and isinstance(data.get("children"), list):
            node["children"] = [_node_from_raw(x) for x in data["children"]]
            node["children"] = [x for x in node["children"] if x]
        return node
    if isinstance(data, list):
        children = [x for x in (_node_from_raw(item) for item in data) if x]
        if not children:
            return None
        return {"label": title or "概览", "children": children}
    raw = _strip_fence(str(data or ""))
    if not raw:
        return None
    try:
        loaded = json.loads(raw)
    except (ValueError, TypeError):
        loaded = None
    if isinstance(loaded, (dict, list)):
        return parse_tree(loaded, title)
    return _parse_outline_tree(raw, title)


def _wrap_label(label: str, font, max_width: int, draw) -> list[str]:
    out: list[str] = []
    for paragraph in str(label or "").splitlines() or [""]:
        text = paragraph.strip()
        if not text:
            continue
        # 中文按字符宽度贪心换行，兼容中英混排
        cur = ""
        for ch in text:
            trial = cur + ch
            try:
                width = draw.textlength(trial, font=font)
            except Exception:
                width = len(trial) * 14
            if cur and width > max_width:
                out.append(cur)
                cur = ch
            else:
                cur = trial
        if cur:
            out.append(cur)
    return out or [""]


def _assign_tree_positions(root: dict, box_w: int, gap_x: int, gap_y: int):
    """返回 (nodes, edges, width, height)；nodes: (x, y, w, h, depth, lines)。"""
    from PIL import Image, ImageDraw

    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)
    fonts = {d: _load_font(15 if d == 0 else 14, bold=(d <= 1)) for d in range(MAX_TREE_DEPTH + 1)}
    nodes: list[dict] = []
    edges: list[tuple[int, int]] = []
    counter = 0

    def measure(node: dict, depth: int) -> dict:
        nonlocal counter
        if counter >= MAX_NODES or depth > MAX_TREE_DEPTH:
            return {"node": node, "depth": depth, "w": box_w, "h": 30,
                    "lines": ["…（节点过多已省略）"], "children": [], "truncated": True}
        counter += 1
        font = fonts.get(depth, fonts[MAX_TREE_DEPTH])
        lines = _wrap_label(node.get("label") or "", font, box_w - 20, draw)
        line_h = 20
        own_h = max(34, 18 + line_h * len(lines))
        children = [measure(c, depth + 1) for c in node.get("children") or []]
        children = [c for c in children if c]
        child_w = sum(c["w"] for c in children) + gap_x * max(0, len(children) - 1)
        w = max(box_w, child_w)
        if not children:
            h = own_h
        else:
            max_child_h = max(c["h"] for c in children)
            h = own_h + gap_y + max_child_h
        return {"node": node, "depth": depth, "w": w, "h": h,
                "own_h": own_h, "lines": lines, "children": children}

    layout = measure(root, 0)

    def place(item: dict, left: int, top: int, parent_idx: int | None = None) -> None:
        idx = len(nodes)
        x = left + (item["w"] - box_w) // 2
        nodes.append({
            "x": x, "y": top, "w": box_w, "h": item["own_h"],
            "depth": item["depth"], "lines": item["lines"],
        })
        if parent_idx is not None:
            edges.append((parent_idx, idx))
        if item["children"]:
            child_left = left
            for child in item["children"]:
                place(child, child_left, top + item["own_h"] + gap_y, idx)
                child_left += child["w"] + gap_x

    place(layout, 0, 0)
    width = max([n["x"] + n["w"] for n in nodes] + [layout["w"]]) + 80
    height = max([n["y"] + n["h"] for n in nodes] + [layout["h"]]) + 80
    return nodes, edges, width, height, fonts


def render_tree_png(root: dict, title: str = "") -> tuple[bytes, int]:
    from PIL import Image, ImageDraw

    box_w, gap_x, gap_y = 210, 28, 46
    nodes, edges, content_w, content_h, fonts = _assign_tree_positions(
        root, box_w, gap_x, gap_y)
    title_h = 70 if title else 20
    width = min(3600, max(640, content_w))
    height = min(4800, max(320, content_h + title_h))
    img = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    if title:
        title_font = _load_font(26, bold=True)
        draw.text((40, 24), title[:60], fill="#1F2937", font=title_font)
    ox, oy = 40, title_h

    # 先画连线，再画卡片，避免线条压在文字上
    for parent_idx, child_idx in edges:
        p, c = nodes[parent_idx], nodes[child_idx]
        px = ox + p["x"] + box_w // 2
        py = oy + p["y"] + p["h"]
        cx = ox + c["x"] + box_w // 2
        cy = oy + c["y"]
        mid_y = (py + cy) // 2
        draw.line([(px, py), (px, mid_y), (cx, mid_y), (cx, cy)], fill="#9CA3AF", width=2)
        draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill="#6B7280")

    for n in nodes:
        x, y = ox + n["x"], oy + n["y"]
        w, h, depth = box_w, n["h"], n["depth"]
        fill, stroke = _PALETTE[min(depth, len(_PALETTE) - 1)]
        draw.rounded_rectangle((x, y, x + w, y + h), radius=10, fill=fill,
                               outline=stroke, width=2)
        font = fonts.get(depth, fonts[0])
        line_h = 20
        ty = y + (h - line_h * len(n["lines"])) // 2 + 1
        for line in n["lines"]:
            try:
                tw = draw.textlength(line, font=font)
            except Exception:
                tw = len(line) * 14
            draw.text((x + (w - tw) / 2, ty), line, fill="#111827", font=font)
            ty += line_h
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), len(nodes)


def _parse_flow_items(data: Any) -> list[str]:
    if isinstance(data, list):
        return [str(x).strip() for x in data if str(x).strip()][:40]
    raw = _strip_fence(str(data or ""))
    try:
        loaded = json.loads(raw)
    except (ValueError, TypeError):
        loaded = None
    if isinstance(loaded, list):
        return [str(x).strip() for x in loaded if str(x).strip()][:40]
    if isinstance(loaded, dict) and isinstance(loaded.get("steps"), list):
        return [str(x).strip() for x in loaded["steps"] if str(x).strip()][:40]
    return [_BULLET_RE.sub("", ln).strip() for ln in raw.splitlines()
            if _BULLET_RE.sub("", ln).strip()][:40]


def render_flow_png(steps: list[str], title: str = "") -> tuple[bytes, int]:
    from PIL import Image, ImageDraw

    steps = steps[:30]
    per_row = 3 if len(steps) > 3 else max(1, len(steps))
    box_w, box_h, gap_x, gap_y = 280, 66, 50, 34
    rows = (len(steps) + per_row - 1) // per_row
    width = 80 + per_row * box_w + (per_row - 1) * gap_x
    title_h = 70 if title else 20
    height = title_h + 40 + max(1, rows) * box_h + max(0, rows - 1) * gap_y
    img = Image.new("RGB", (max(420, width), height), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    if title:
        draw.text((40, 24), title[:60], fill="#1F2937", font=_load_font(26, bold=True))
    font = _load_font(15)
    positions = {}
    for i, step in enumerate(steps):
        r, c = divmod(i, per_row)
        x = 40 + c * (box_w + gap_x)
        y = title_h + r * (box_h + gap_y)
        positions[i] = (x, y)
        fill, stroke = _PALETTE[i % len(_PALETTE)]
        draw.rounded_rectangle((x, y, x + box_w, y + box_h), radius=10,
                               fill=fill, outline=stroke, width=2)
        lines = _wrap_label(f"{i + 1}. {step}", font, box_w - 24, draw)[:2]
        ty = y + 12
        for line in lines:
            draw.text((x + 12, ty), line, fill="#111827", font=font)
            ty += 20
        if c + 1 < per_row and i + 1 < len(steps):
            ax, ay = x + box_w, y + box_h // 2
            draw.line([(ax + 6, ay), (ax + gap_x - 8, ay)], fill="#6B7280", width=2)
            draw.polygon([(ax + gap_x - 8, ay - 6), (ax + gap_x, ay),
                          (ax + gap_x - 8, ay + 6)], fill="#6B7280")
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), len(steps)


def _parse_bar_items(data: Any) -> list[tuple[str, float]]:
    if isinstance(data, dict):
        items = list(data.items())
    elif isinstance(data, list):
        items = []
        for row in data:
            if isinstance(row, dict):
                label = _as_label(row)
                value = row.get("value") or row.get("count") or row.get("num") or 0
                items.append((label, value))
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                items.append((str(row[0]), row[1]))
    else:
        raw = _strip_fence(str(data or ""))
        try:
            return _parse_bar_items(json.loads(raw))
        except (ValueError, TypeError):
            items = []
            for ln in raw.splitlines():
                m = re.match(r"^\s*(?:[-*]\s*)?(.+?)[:：\s]+(-?\d+(?:\.\d+)?)\s*$", ln)
                if m:
                    items.append((m.group(1).strip(), m.group(2)))
    out: list[tuple[str, float]] = []
    for label, value in items:
        try:
            out.append((str(label).strip(), float(value)))
        except (TypeError, ValueError):
            continue
    return out[:30]


def render_bar_png(items: list[tuple[str, float]], title: str = "") -> tuple[bytes, int]:
    from PIL import Image, ImageDraw

    items = items[:25]
    label_font = _load_font(15)
    probe = Image.new("RGB", (10, 10), "white")
    pdraw = ImageDraw.Draw(probe)
    label_w = 180
    for label, _ in items:
        try:
            label_w = max(label_w, int(pdraw.textlength(label, font=label_font)) + 24)
        except Exception:
            pass
    label_w = min(360, label_w)
    width = max(520, label_w + 360 + 120)
    title_h = 70 if title else 20
    row_h = 34
    height = title_h + 30 + max(1, len(items)) * row_h
    img = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    if title:
        draw.text((40, 24), title[:60], fill="#1F2937", font=_load_font(26, bold=True))
    max_val = max([abs(v) for _, v in items] + [1.0])
    bar_max = width - label_w - 120
    for i, (label, value) in enumerate(items):
        y = title_h + 10 + i * row_h
        draw.text((20, y + 5), label[:32], fill="#111827", font=label_font)
        bx = label_w + 20
        bw = max(2, int(bar_max * abs(value) / max_val))
        color = _PALETTE[i % len(_PALETTE)][1]
        draw.rounded_rectangle((bx, y + 4, bx + bw, y + 25), radius=5, fill=color)
        draw.text((bx + bw + 8, y + 5), f"{value:g}", fill="#374151", font=label_font)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), len(items)


def render_diagram(kind: str, title: str, data: Any) -> tuple[bytes, int]:
    """同步渲染入口（供 to_thread 调用）；返回 (png_bytes, item_count)。"""
    kind = str(kind or "tree").strip().lower()
    if kind in ("tree", "org", "mindmap", "hierarchy", "组织架构", "树形图"):
        root = parse_tree(data, title)
        if not root:
            raise ValueError("data 无法解析成树形结构（请传嵌套 JSON 或缩进大纲）")
        return render_tree_png(root, title)
    if kind in ("flow", "flowchart", "process", "流程图"):
        steps = _parse_flow_items(data)
        if not steps:
            raise ValueError("data 无法解析成流程步骤（请传步骤列表或每行一步）")
        return render_flow_png(steps, title)
    if kind in ("bar", "chart", "柱状图"):
        items = _parse_bar_items(data)
        if not items:
            raise ValueError("data 无法解析成数值项（请传 {标签: 数值} 或 [{label,value}]）")
        return render_bar_png(items, title)
    raise ValueError(f"不支持的图表类型 kind={kind!r}（可用：tree / flow / bar）")


async def _upload_png(data: bytes) -> str | None:
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        return await rehost_bytes(session, data)


async def tool_render_diagram(args: dict, ctx: dict) -> str:
    """TOOL_REGISTRY 执行器：渲染 + 上传 + 返回可直接放进答复的 markdown 图片。"""
    a = args or {}
    kind = str(a.get("kind") or "tree").strip()
    title = str(a.get("title") or "").strip()[:60]
    data = a.get("data")
    if data is None or (isinstance(data, str) and not data.strip()):
        return f"{FAIL_PREFIX}：缺少 data（要绘制的树形/流程/数值数据）"
    try:
        png, count = await asyncio.to_thread(render_diagram, kind, title, data)
    except Exception as exc:
        return f"{FAIL_PREFIX}：{type(exc).__name__}: {exc}"
    try:
        url = await _upload_png(png)
    except Exception as exc:
        print(f"[DIAGRAM] 上传图片异常: {type(exc).__name__}: {exc}")
        url = None
    if not url:
        return (f"{FAIL_PREFIX}：图片已生成（{len(png)} 字节）但上传图床失败，"
                "钉钉无法显示本地图片；请稍后重试")
    label = (title or "图表").replace("]", "）").replace("[", "（")
    print(f"[DIAGRAM] {kind} 渲染成功: {count} 项, {len(png)} 字节 -> {url[:80]}")
    return (f"图表已生成（类型: {kind}，共 {count} 项）\n"
            f"图片地址: {url}\n"
            f"![{label}]({url})")
