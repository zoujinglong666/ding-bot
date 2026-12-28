import asyncio
import json
import os
import re
import time
from pathlib import Path

from app.intent.agent_intent import (
    _name_query, _name_variants, _norm_text, _query_candidates,
)
from app.integrations.dws_client import (
    CACHE, _find_lists, _pick, _remaining, _strip_highlight, run_dws_json,
)


def _norm_dept(s: str) -> str:
    """部门名归一化：去高亮标签、空格、横线、斜杠，便于路径匹配"""
    return re.sub(r"[\s\-_/]+", "", _strip_highlight(str(s or "")))


# 单次按部门递归拉成员的成员数上限：全公司/一级大部门含 200+ 子部门时
# 逐个 list-children/list-members 会超过 90 秒工具预算（t74c6d5ac 卡死 93 秒）。
# 超限时快速返回“请指定更小子部门 + 候选子部门”，而不是硬跑到超时。
CONTACT_DEPT_MAX_MEMBERS = int(os.getenv("CONTACT_DEPT_MAX_MEMBERS", "150") or 150)


# 钉钉性别字段编码不统一：0 未知 / 1 男 / 2 女，也有直接返回中文或 male/female 的情况。
_GENDER_ALIASES = {"1": "男", "2": "女", "m": "男", "f": "女",
                   "male": "男", "female": "女", "man": "男", "woman": "女"}

# 钉钉通讯录接口（user search / user get / dept list-members）都不返回性别，
# 但「女运维」这类查询又必须能筛。这里支持一份本地映射作为补充数据源：
#   data/employee_gender.json = {"姓名或工号或userId": "女"}
# 文件不存在时不生效（不影响其它功能），修改后无需重启（按 mtime 自动重载）。
_GENDER_FILE = Path(__file__).resolve().parents[2] / "data" / "employee_gender.json"
_GENDER_CACHE: dict = {"mtime": None, "data": {}}


def _load_gender_overrides() -> dict:
    try:
        mtime = _GENDER_FILE.stat().st_mtime
    except OSError:
        return {}
    if _GENDER_CACHE.get("mtime") == mtime:
        return _GENDER_CACHE.get("data") or {}
    data: dict = {}
    try:
        loaded = json.loads(_GENDER_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = {str(k).strip(): str(v).strip() for k, v in loaded.items()
                    if str(k).strip() and str(v).strip() in ("男", "女")}
    except (OSError, ValueError):
        data = {}
    _GENDER_CACHE.update({"mtime": mtime, "data": data})
    return data


def _person_gender(person: dict, name: str = "") -> str:
    """读取性别，返回「男/女」；读不到返回空串（不臆测）。

    优先级：本地映射（姓名/工号/userId）→ 接口字段（gender/sex）。
    """
    if not isinstance(person, dict):
        person = {}
    overrides = _load_gender_overrides()
    if overrides:
        keys = (name,
                str(_pick(person, "name", "nick", "userName") or ""),
                str(_pick(person, "jobNumber", "orgJobNumber") or ""),
                str(_pick(person, "userId", "orgUserId") or ""))
        for key in keys:
            key = str(key or "").strip()
            if not key:
                continue
            # 通讯录里的名字常带昵称：「吴亮（吴亮）」「Jane（程伊苗）」。
            # 映射表按主名或真名维护都要能命中。
            for variant in _name_variants(key):
                if variant and variant in overrides:
                    return overrides[variant]
    raw = _pick(person, "gender", "sex", "genderType")
    text = str(raw if raw is not None else "").strip()
    if not text:
        return ""
    if text in ("男", "女"):
        return text
    return _GENDER_ALIASES.get(text.lower(), "")


async def _dept_members_direct(dept_id: str) -> list[dict]:
    """部门本级直属成员（不含子部门）"""
    data = await run_dws_json(
        ["contact", "dept", "list-members", "--ids", str(dept_id), "-f", "json"],
        timeout=45)
    if not data:
        return []
    inner = data.get("result", data) if isinstance(data, dict) else data
    if isinstance(inner, dict):
        members = (inner.get("deptUserList") or inner.get("userlist")
                   or inner.get("list") or [])
    elif isinstance(inner, list):
        members = inner
    else:
        members = []
    out = []
    for m in members:
        if not isinstance(m, dict):
            continue
        info = m.get("userInfo") if isinstance(m.get("userInfo"), dict) else {}
        name = _pick(info, "name", "userName") or _pick(m, "name", "userName")
        if not name:
            continue
        out.append({
            "name": str(name),
            "title": _strip_highlight(_pick(info, "title", "position")
                                      or _pick(m, "title", "position")),
            "userId": str(_pick(info, "userId", "userid") or _pick(m, "userId", "")),
            # 性别只用于「女运维」这类筛选，不进入面向用户的输出
            "gender": _person_gender(info, str(name)) or _person_gender(m, str(name)),
        })
    return out


async def _dept_children(dept_id: str) -> list[dict]:
    """直接子部门列表"""
    data = await run_dws_json(
        ["contact", "dept", "list-children", "--ids", str(dept_id), "-f", "json"],
        timeout=45)
    if not data:
        return []
    items = data.get("result") if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = items.get("deptList") or items.get("children") or []
    if not isinstance(items, list):
        return []
    out = []
    for d in items:
        if isinstance(d, dict) and d.get("deptId"):
            out.append({"deptId": str(d["deptId"]),
                        "name": _strip_highlight(d.get("deptName") or "")})
    return out


async def _collect_dept_members(dept_id: str, depth: int = 0,
                                visited: set | None = None) -> dict:
    """递归汇总部门及其所有子部门成员，按 userId/姓名去重"""
    if visited is None:
        visited = set()
    if dept_id in visited or depth > 6:
        return {"direct": [], "all": [], "children": []}
    visited.add(dept_id)
    direct, children = await asyncio.gather(
        _dept_members_direct(dept_id), _dept_children(dept_id))
    all_members = list(direct)
    if children:
        results = await asyncio.gather(*(
            _collect_dept_members(c["deptId"], depth + 1, visited)
            for c in children
        ))
        for r in results:
            all_members.extend(r["all"])
    seen, uniq = set(), []
    for m in all_members:
        key = m.get("userId") or m.get("name")
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(m)
    return {"direct": direct, "all": uniq, "children": children}


async def _dept_search_candidates(dept: str) -> list[tuple[str, str]] | str:
    """部门名搜索归一化后的候选列表 [(deptId, deptName)]；查询失败返回错误字符串。"""
    segments = [s for s in re.split(r"[-/]", dept) if s.strip()]
    query = segments[-1] if len(segments) > 1 else dept
    data = await run_dws_json(["contact", "dept", "search", "--query", query, "-f", "json"])
    if not data:
        return "查询失败（无权限或服务异常）"
    inner = data.get("result", data) if isinstance(data, dict) else data
    if isinstance(inner, dict):
        depts = (inner.get("deptList") or inner.get("items")
                 or inner.get("depts") or [])
    elif isinstance(inner, list):
        depts = inner
    else:
        depts = []
    candidates = []
    for d in depts:
        if not isinstance(d, dict):
            continue
        did = _pick(d, "id", "deptId")
        name = _pick(d, "name", "deptName")
        if did and name:
            candidates.append((str(did), str(name)))
    # 带路径的查询：优先完整路径精确/后缀匹配，再用最后两级过滤同名部门
    if candidates:
        full = _norm_dept(dept)
        exact = [
            (did, name) for did, name in candidates
            if full and _norm_dept(name).endswith(full)
        ]
        if exact:
            candidates = exact
        elif len(segments) > 1:
            key_parts = [_norm_dept(s) for s in segments[-2:] if _norm_dept(s)]
            matched = [
                (did, name) for did, name in candidates
                if all(part in _norm_dept(name) for part in key_parts)
            ]
            if matched:
                candidates = matched
    return candidates


async def _resolve_dept_target(dept: str) -> tuple[str, str] | str:
    """把部门名解析成唯一 (deptId, deptName)；失败或多候选时返回可读错误。"""
    candidates = await _dept_search_candidates(dept)
    if isinstance(candidates, str):
        return candidates
    if not candidates:
        return f"没有找到「{dept}」相关的部门"
    if len(candidates) > 1:
        lines = [f"- {_strip_highlight(name)}（deptId: {did}）" for did, name in candidates[:10]]
        return (f"「{dept}」匹配到 {len(candidates)} 个部门，请用完整部门路径再问一次：\n"
                + "\n".join(lines))
    dept_id, dept_name = candidates[0]
    return dept_id, _strip_highlight(dept_name)


async def describe_dept_candidates(dept: str, limit: int = 10) -> str | None:
    """多候选部门的确定性说明（含各部门人数），供计数类问答给出可核对的数字。

    只给出每个候选部门各自的 memberCount（含子部门），不擅自替用户选一个部门；
    查询失败或无多候选时返回 None，由调用方走原有单部门/报错路径。
    """
    candidates = await _dept_search_candidates(dept)
    if isinstance(candidates, str) or len(candidates) <= 1:
        return None
    picked = candidates[:max(1, int(limit))]
    counts = await asyncio.gather(*(_dept_member_count(did) for did, _ in picked))
    lines = []
    for (did, name), count in zip(picked, counts, strict=True):
        suffix = f"{count} 人" if count is not None else "人数暂不可用"
        lines.append(f"- {_strip_highlight(name)}（deptId: {did}）：{suffix}")
    more = f"\n…还有 {len(candidates) - len(picked)} 个候选" if len(candidates) > len(picked) else ""
    return (f"「{dept}」匹配到 {len(candidates)} 个部门，各部门人数如下（含子部门）：\n"
            + "\n".join(lines) + more
            + "\n如果你指的是其中某个部门，用完整部门路径再问一次即可。")


async def _dept_info(dept_id: str) -> dict:
    """读取单个部门详情（名称/路径/负责人/人数）；失败返回空 dict。"""
    data = await run_dws_json(
        ["contact", "dept", "get-info", "--dept-id", str(dept_id), "-f", "json"], timeout=15)
    if not isinstance(data, dict):
        return {}
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    if not isinstance(res, dict):
        return {}
    managers = []
    for m in res.get("deptManagers") or []:
        if isinstance(m, dict):
            name = _strip_highlight(str(m.get("name") or "")).strip()
            if name:
                managers.append(name)
    try:
        count = int(res.get("memberCount"))
    except (TypeError, ValueError):
        count = None
    return {
        "deptId": str(res.get("deptId") or dept_id),
        "name": _strip_highlight(str(res.get("deptName") or "")).strip(),
        "path": _strip_highlight(str(res.get("deptPathName") or "")).strip(),
        "managers": managers,
        "count": count,
    }


DEPT_TREE_BUDGET_SECONDS = 35.0


async def build_dept_tree(dept_id: str, *, include_members: bool = False,
                          depth: int = 3, max_nodes: int = 120,
                          deadline_s: float = DEPT_TREE_BUDGET_SECONDS) -> dict:
    """递归组装部门树（含负责人/人数，可选直属成员），供组织架构图渲染使用。

    只读公开字段；节点超过上限或时间预算用尽时停止展开并如实标注 `truncated`，
    不编造缺失层级。钉钉接口每次 CLI 调用约 1.5 秒：全公司树若逐个串行/两段式
    await 很容易超过工具 90 秒上限（2026-12-25 t05474a81），所以这里：
    1. 单个部门的详情/成员/子部门三路并发（原来先详情再成员+子部门两轮）；
    2. 信号量 8（原 4）；
    3. 进入节点前先扣节点预算，避免已经耗尽预算仍继续发接口；
    4. 内置墙钟预算，超时返回已拿到的真实部分并标 `truncated`，由工具结果如实告知。
    """
    started = time.monotonic()
    deadline = started + max(0.1, float(deadline_s or DEPT_TREE_BUDGET_SECONDS))
    budget = {"left": max(1, int(max_nodes)), "truncated": False}
    sem = asyncio.Semaphore(8)

    def _expired() -> bool:
        return time.monotonic() >= deadline

    async def guarded(fn, *args):
        """在剩余预算内执行单个只读接口；超时/无预算返回 None 并标记截断。"""
        if _expired():
            budget["truncated"] = True
            return None
        async with sem:
            if _expired():
                budget["truncated"] = True
                return None
            remaining = max(0.1, deadline - time.monotonic())
            try:
                return await asyncio.wait_for(fn(*args), timeout=remaining)
            except TimeoutError:
                budget["truncated"] = True
                return None

    async def _empty_list() -> list:
        return []

    async def walk(did: str, level: int, seen: set,
                   fallback_name: str = "") -> dict | None:
        if did in seen:
            # 组织架构偶有环（子部门指回上级）：直接跳过，不再白调一轮接口
            budget["truncated"] = True
            return None
        if budget["left"] <= 0 or _expired():
            budget["truncated"] = True
            return None
        budget["left"] -= 1
        tasks = [
            guarded(_dept_info, did),
            guarded(_dept_children, did),
        ]
        if include_members and level < depth:
            tasks.append(guarded(_dept_members_direct, did))
        else:
            tasks.append(_empty_list())
        info, children, direct = await asyncio.gather(*tasks)
        info = info if isinstance(info, dict) else {}
        name = info.get("name") or fallback_name or f"部门{did}"
        node: dict = {"label": name, "children": []}
        if info.get("count") is not None:
            node["count"] = info["count"]
        managers = info.get("managers") or []
        if managers:
            node["manager"] = "、".join(managers[:2])
        if level >= depth or did in seen or budget["left"] <= 0:
            if level < depth and did not in seen and children:
                budget["truncated"] = True
            return node
        seen = seen | {did}
        if include_members and isinstance(direct, list):
            manager_names = set(managers)
            for m in direct[:60]:
                if budget["left"] <= 0 or _expired():
                    budget["truncated"] = True
                    break
                if not isinstance(m, dict) or not m.get("name"):
                    continue
                if m["name"] in manager_names and len(manager_names) == 1:
                    continue  # 负责人已在部门卡片上展示，避免重复画一次
                title = m.get("title") or ""
                label = f"{m['name']} · {title}" if title else m["name"]
                node["children"].append({"label": label})
                budget["left"] -= 1
        children = [c for c in (children or []) if isinstance(c, dict) and c.get("deptId")]
        if children and budget["left"] > 0 and not _expired():
            slots = min(len(children), budget["left"])
            if slots < len(children):
                budget["truncated"] = True
            kids = await asyncio.gather(*(
                walk(c["deptId"], level + 1, seen, c.get("name") or "")
                for c in children[:slots]))
            node["children"].extend(k for k in kids if k)
            if any(k is None for k in kids):
                budget["truncated"] = True
        elif children:
            budget["truncated"] = True
        return node

    root = await walk(str(dept_id), 0, set()) or {
        "label": f"部门{dept_id}", "children": []}
    root["label"] = _strip_highlight(root.get("label") or "")
    if budget["truncated"]:
        root["truncated"] = True
        root["note"] = ("组织架构节点过多或接口较慢，已按时间/节点预算截断；"
                        "未展示部分未编造，可指定更小部门/缩小 depth 再查")
    return root


async def _tool_dept_tree(args: dict, ctx: dict) -> str:
    """contacts{scope:'dept_tree'}：返回部门组织架构树 JSON（可交给 render_diagram）。"""
    dept = str((args or {}).get("dept") or "").strip()
    try:
        include_members = int((args or {}).get("include_members") or 0) == 1
    except (TypeError, ValueError):
        include_members = False
    try:
        depth = max(1, min(5, int((args or {}).get("depth") or 3)))
    except (TypeError, ValueError):
        depth = 3
    dept_id, dept_name = "1", "公司组织架构"
    if dept:
        resolved = await _resolve_dept_target(dept)
        if isinstance(resolved, str):
            # 歧义/未找到都不能当成功证据：带「未找到」前缀让执行层触发修复重查
            # （并把候选 deptId/路径完整回喂给模型，下一步可用完整路径重查）。
            if resolved.startswith(("查询失败", "没有找到", "未找到")):
                return resolved
            return f"未找到唯一部门：{resolved}"
        dept_id, dept_name = resolved
    elif include_members:
        # 全公司带成员节点会过大：未指定部门时不展开成员，保持输出可控。
        include_members = False
    tree = await build_dept_tree(dept_id, include_members=include_members, depth=depth)
    if not tree.get("label") or tree.get("label") == "部门1":
        tree["label"] = dept_name
    return json.dumps(tree, ensure_ascii=False)


async def get_dept_leaders(dept: str) -> str:
    """按部门/小组名查部门负责人（只读，仅公开字段）。

    与 _search_dept_members 的区别：后者返回成员名单，本函数返回 deptManagers。
    「XX 部门/组/中心的一把手/负责人是谁」必须走这里，不能退回成员名单或公司级高管。
    """
    dept = (dept or "").strip()
    if not dept:
        return ""
    resolved = await _resolve_dept_target(dept)
    if isinstance(resolved, str):
        return resolved
    dept_id, dept_name = resolved
    info = await run_dws_json(
        ["contact", "dept", "get-info", "--dept-id", dept_id, "-f", "json"])
    if not info or not info.get("success"):
        return f"查询「{dept_name}」负责人失败，稍后再试"
    managers = ((info.get("result") or {}).get("deptManagers") or [])
    people = []
    for m in managers:
        if not isinstance(m, dict):
            continue
        name = _strip_highlight(str(m.get("name") or "").strip())
        uid = str(m.get("userid") or m.get("userId") or "").strip()
        if name:
            people.append(name + (f"（userId: {uid}）" if uid else ""))
    if not people:
        return f"「{dept_name}」在通讯录里没有登记部门负责人"
    return (f"「{dept_name}」的负责人：\n"
            + "\n".join(f"- {p}" for p in people[:3]))


async def _search_dept_members(dept: str, gender: str = "") -> str:
    """按部门名查成员：先 dept search 解析唯一 deptId，再 list-members；多候选时不猜"""
    resolved = await _resolve_dept_target(dept)
    if isinstance(resolved, str):
        return resolved
    dept_id, dept_name = resolved
    info = await _dept_info(dept_id)
    total = info.get("count")
    if total is not None and int(total) > CONTACT_DEPT_MAX_MEMBERS:
        children = await _dept_children(dept_id)
        picked = children[:15]
        lines = [
            f"查询范围过大：「{dept_name}」含子部门共 {int(total)} 位成员，"
            f"超过单次部门成员查询上限（{CONTACT_DEPT_MAX_MEMBERS} 人），未展开全量名单。",
            "请告知用户范围过大并让其指定更小的子部门再查（不要逐个部门反复调用拼全员）：",
        ]
        lines.extend(f"- {child['name']}" for child in picked)
        if len(children) > len(picked):
            lines.append(f"…还有 {len(children) - len(picked)} 个子部门")
        return "\n".join(lines)
    result = await _collect_dept_members(dept_id)
    direct = result["direct"]
    members = result["all"]
    children = result["children"]
    if not members:
        return f"「{dept_name}」暂无成员"
    if gender:
        # 只保留登记为指定性别的成员；性别未知的人不算命中，避免把男的留在「女运维」里。
        kept = [m for m in members if m.get("gender") == gender]
        if not kept:
            return (f"「{dept_name}」共 {len(members)} 位成员，没有登记为「{gender}」的"
                    "（性别字段可能未公开）")
        members = kept
        direct = [m for m in direct if m.get("gender") == gender]
        children = []
        header = f"查到「{dept_name}」的 {len(members)} 位「{gender}」成员"
    elif children:
        sub_count = max(0, len(members) - len(direct))
        header = (f"查到「{dept_name}」含子部门共 {len(members)} 位成员"
                  f"（直属 {len(direct)} 位；子部门 {sub_count} 位）")
    else:
        header = f"查到「{dept_name}」的 {len(members)} 位成员"
    lines = []
    for m in members[:80]:
        bits = [m["name"]]
        if m.get("title"):
            bits.append(f"职位: {m['title']}")
        lines.append("- " + " | ".join(bits))
    return f"{header}（仅公开字段）：\n" + "\n".join(lines)


# 英文职位/口语说法 → 中文职务（钉钉职位字段是中文，直接搜 CEO 会查不到）
_ROLE_ALIASES = {
    "ceo": ["董事长", "首席执行官", "总裁", "总经理"],
    "cto": ["首席技术官", "技术总监", "研发总监"],
    "cfo": ["首席财务官", "财务总监"],
    "coo": ["首席运营官", "运营总监"],
    "cmo": ["首席营销官", "市场总监", "营销总监"],
    "cio": ["首席信息官", "信息总监"],
    "chro": ["首席人力资源官", "人力资源总监"],
    "hr": ["人力资源总监", "人力资源负责人"],
    "hrd": ["人力资源总监"],
    "vp": ["副总裁", "副总经理"],
    "老板": ["董事长", "总经理", "总裁"],
    "一把手": ["董事长", "总裁", "总经理"],
    "最高领导": ["董事长", "总裁", "总经理"],
    "最大领导": ["董事长", "总裁", "总经理"],
    "财务负责人": ["财务总监", "财务经理"],
    "技术负责人": ["技术总监", "研发总监", "技术经理"],
    "运营负责人": ["运营总监", "运营经理"],
    "人力资源负责人": ["人力资源总监", "人事经理"],
    "人事负责人": ["人力资源总监", "人事经理"],
}


async def _search_people_raw(query: str, filter_role: str = "") -> dict[str, dict] | None:
    """按关键词搜人；filter_role 非空时只保留职位命中的候选。API 失败返回 None"""
    data = await run_dws_json(
        ["contact", "user", "search", "--query", query, "-f", "json"])
    if not data:
        return None
    people: dict[str, dict] = {}
    for lst in _find_lists(data.get("data") or data):
        for p in lst:
            if not isinstance(p, dict):
                continue
            pname = str(_pick(p, "name", "nick", "userName")).strip()
            if not pname:
                continue
            title = _strip_highlight(_pick(p, "title", "position"))
            # 职位查询：只保留 title 真正命中岗位关键词的人，避免把同名的人混进来
            if filter_role and filter_role.lower() not in title.lower():
                continue
            # 查「董事长/总经理」这类岗位时排除「董事长助理」等辅助岗
            if filter_role and not re.search(r"(助理|秘书|总助)", filter_role) \
                    and re.search(r"(助理|秘书)", title):
                continue
            pid = _pick(p, "userId", "openDingTalkId")
            people[pid or pname] = p  # QC-去重
    return people


_BATCH_NAMES_MAX = 20
_BATCH_CONTACT_CONCURRENCY = 5


def normalize_contact_names(raw) -> list[str]:
    """contacts.names 归一：数组或逗号/顿号分隔字符串 → 去重短列表。"""
    if isinstance(raw, (list, tuple)):
        items = [str(x).strip() for x in raw]
    else:
        items = [x.strip() for x in re.split(r"[,，、;；\n]+", str(raw or ""))]
    return list(dict.fromkeys(x for x in items if x))[:_BATCH_NAMES_MAX]


CONTACT_FILTER_HINT = (
    "请提供 name（姓名）、dept（部门名）、names（多个姓名/姓氏批次）或 role（职位/岗位）")


def contact_filter_present(args: dict) -> bool:
    """contacts 是否带了查询条件（name/names/dept/role/gender 的统一口径）。"""
    a = args or {}
    return bool(normalize_contact_names(a.get("names"))
                or any(str(a.get(k) or "").strip()
                       for k in ("name", "dept", "role", "gender")))


def contact_search_filter_present(args: dict) -> bool:
    """scope=search 实际可执行所需的过滤条件（钉钉 user search 必须有查询词）。"""
    a = args or {}
    return bool(normalize_contact_names(a.get("names"))
                or any(str(a.get(k) or "").strip()
                       for k in ("name", "dept", "role")))


def validate_contacts_args(args: dict) -> str:
    """contacts 契约级前置校验（ToolRegistry validate hook 唯一调用）。

    显式 scope=search 必须带可检索的过滤条件；`limit` 只是展示条数上限，
    不能代替过滤条件，也不能用来“拉全公司名单”（钉钉通讯录无一次拉全员接口）。
    scope=profile / group / dept_tree 不受此限制。
    """
    a = args or {}
    scope = str(a.get("scope") or "").strip().lower()
    if scope == "search" and not contact_search_filter_present(a):
        return CONTACT_FILTER_HINT
    return ""


def contact_scope(args: dict) -> str:
    """contacts 子范围唯一归属：profile / search / group / dept_tree / org_members。

    执行层（reply_bot._tool_contacts）与证据层（tool_evidence._contacts_scope）
    都读这一份，避免新增参数时两边各写一份判断。
    """
    a = args or {}
    scope = str(a.get("scope") or "").strip().lower()
    if scope in ("profile", "search", "group", "dept_tree", "org_members"):
        return scope
    if str(a.get("user_id") or "").strip():
        return "profile"
    if contact_filter_present(a):
        return "search"
    return "profile"  # 无参数 = 查本人


async def _search_contacts_batch(names: list[str], gender: str,
                                       limit: int) -> str:
    """一次调用批量查多个姓名/姓氏：并发查询（有界），按查询词分组返回。

    长工具链（如逐个姓氏查 10 次、每次间隔一次模型调用）会耗尽 ReAct 轮次并
    让答复只完成一半；批量入口把「多个互不依赖的查人」收进一次工具调用，
    每条查询仍复用同一 `_tool_search_contact` 口径（公开字段/limit/性别过滤），
    这里只负责并发编排与分组呈现。
    """
    sem = asyncio.Semaphore(_BATCH_CONTACT_CONCURRENCY)

    async def _one(q: str) -> tuple[str, str]:
        async with sem:
            out = await _tool_search_contact(
                {"name": q, "gender": gender, "limit": limit}, {})
        return q, out

    results = await asyncio.gather(*(_one(q) for q in names))
    blocks = [f"【{q}】\n{out}" for q, out in results]
    return (f"并行查询 {len(names)} 个姓名/姓氏（每个只返回公开字段，"
            f"每组最多 {limit} 位）：\n" + "\n\n".join(blocks))


async def _tool_search_contact(args: dict, ctx: dict) -> str:
    """F9 查人/部门/职位（QC：只保留公开字段，脱敏由输出层兜底；结果含个人信息不缓存 §5.9）"""
    dept = (args.get("dept") or "").strip()
    name = (args.get("name") or "").strip()
    role = (args.get("role") or "").strip()
    gender = (args.get("gender") or "").strip()
    names = normalize_contact_names(args.get("names"))
    if not dept and not name and not role and not names:
        return CONTACT_FILTER_HINT
    if dept:
        return await _search_dept_members(dept, gender)
    if len(names) > 1 and not role:
        try:
            batch_limit = min(20, max(1, int(args.get("limit") or 8)))
        except (TypeError, ValueError):
            batch_limit = 8
        return await _search_contacts_batch(names, gender, batch_limit)
    if not name and names:
        name = names[0]
    query = role or name
    people = None
    matched_role = role
    for cand in _query_candidates(query):
        people = await _search_people_raw(cand, cand if role else "")
        if people is None:
            return "查询失败（无权限或服务异常）"
        if people:
            if role:
                matched_role = cand
            break
    if role and not people:
        # 英文/口语职位查不到时，用中文职务同义词再搜一遍（CEO → 董事长/总裁…）
        for alias in _ROLE_ALIASES.get(str(matched_role or role).lower(), []):
            people = await _search_people_raw(alias, alias)
            if people is None:
                return "查询失败（无权限或服务异常）"
            if people:
                matched_role = alias
                print(f"[TOOL] 职位「{role}」无结果，改用「{alias}」命中 {len(people)} 人")
                break
    if not people:
        if role:
            return f"没有找到职位为「{role}」的人员"
        return f"没有找到「{name or dept}」相关的人员/部门信息"
    if gender:
        # 「女运维」这类请求必须在这里收口：性别未知的人不算命中，
        # 否则会把男的留在结果里（线上真实反馈）。
        kept = {k: v for k, v in people.items()
                if _person_gender(v) == gender}
        if not kept:
            return f"没有找到性别为「{gender}」的{role or name or '人员'}"
        people = kept
    from app.agent_core.common.names import display_contact_name
    try:
        limit = min(50, max(1, int(args.get("limit") or 8)))
    except (TypeError, ValueError):
        limit = 8
    lines = []
    for p in list(people.values())[:limit]:
        bits = [display_contact_name(p) or str(_pick(p, "name", "nick", "userName"))]
        title = _strip_highlight(_pick(p, "title", "position"))
        if title:
            bits.append(f"职位: {title}")
        deptname = _pick(p, "deptName", "department")
        if deptname:
            bits.append(f"部门: {deptname}")
        lines.append("- " + " | ".join(bits))
    scope = f"职位为「{matched_role}」的" if role else ""
    head = (f"查到 {len(people)} 位{scope}人员（仅公开字段"
            + (f"，展示前 {limit} 位" if len(people) > limit else "") + "）：")
    return head + "\n" + "\n".join(lines)


def _dept_path(depts) -> str:
    """把 depts 列表拼成「一级 / 二级」可读路径（兼容 dict/字符串两种结构）"""
    if not isinstance(depts, list):
        return ""
    names = []
    for d in depts:
        n = _pick(d, "deptName", "name", "deptPath", "path") if isinstance(d, dict) else d
        n = str(n or "").strip()
        if n and n not in names:
            names.append(n)
    return " / ".join(names)


def _contact_model(data) -> tuple[dict, bool | None]:
    """从 contact user get / get-self 的 result[].orgEmployeeModel 中取档案与管理员标记"""
    if not isinstance(data, dict):
        return {}, None
    res = data.get("result")
    if isinstance(res, list) and res and isinstance(res[0], dict):
        m = res[0].get("orgEmployeeModel")
        if isinstance(m, dict):
            return m, res[0].get("isAdmin")
    for lst in _find_lists(data):
        for it in lst:
            if isinstance(it, dict) and isinstance(it.get("orgEmployeeModel"), dict):
                return it["orgEmployeeModel"], it.get("isAdmin")
    return {}, None


def _format_profile(p: dict, is_admin: bool | None = None) -> str:
    """把人员档案投影成给 LLM 的简洁事实（不含手机/邮箱等敏感字段）"""
    if not isinstance(p, dict):
        return ""
    name = str(_pick(p, "orgUserName", "name", "nick", "userName") or "").strip()
    if not name:
        return ""
    lines = [f"姓名：{name}"]
    title = _pick(p, "orgTitle", "title", "position")
    if not title and isinstance(p.get("positions"), list):
        title = "、".join(
            str(x.get("positionName") if isinstance(x, dict) else x)
            for x in p["positions"] if x
        )
    if title:
        lines.append(f"职位：{title}")
    dept = _dept_path(p.get("depts"))
    if dept:
        lines.append(f"部门：{dept}")
    leader = _pick(p, "orgMasterDisplayName", "leaderName", "managerName")
    leader_id = _pick(p, "orgMasterUserId", "leaderId")
    if leader:
        lines.append(f"直属主管：{leader}" + (f"（userId: {leader_id}）" if leader_id else ""))
    labels = p.get("labels")
    if isinstance(labels, list) and labels:
        names = [str(x.get("name") if isinstance(x, dict) else x) for x in labels]
        names = [n for n in names if n and n != "None"]
        if names:
            lines.append(f"角色：{'、'.join(names[:6])}")
    job = _pick(p, "jobNumber", "jobNo")
    if job:
        lines.append(f"工号：{job}")
    org = _pick(p, "orgName", "org")
    if org:
        lines.append(f"组织：{org}")
    if p.get("hasSubordinate") is not None:
        lines.append(f"是否带团队：{'是' if p.get('hasSubordinate') else '否'}")
    if is_admin is not None:
        lines.append(f"管理员：{'是' if is_admin else '否'}")
    return "\n".join(lines)


async def _dept_manager_chain(dept: dict) -> list[tuple[str, str, str]]:
    """沿 deptPathName 从根部门逐级下钻，收集各级部门负责人。
    用于「直属主管未维护」时的智能兜底（只读；结果缓存 10 分钟）"""
    if not isinstance(dept, dict):
        return []
    path_name = str(dept.get("deptPathName") or dept.get("deptName") or "").strip()
    dept_id = str(dept.get("deptId") or dept.get("id") or "").strip()
    ck = ("deptmgr", path_name, dept_id)
    cached = CACHE.get(ck)
    if cached is not None:
        return cached
    segs = [s.strip() for s in re.split(r"[-/\\]", path_name) if s.strip()]
    chain: list[tuple[str, str, str]] = []
    started = time.monotonic()
    any_ok = False
    cur = "1"
    for seg in segs:
        if time.monotonic() - started > 45:
            break
        kids = await run_dws_json(
            ["contact", "dept", "list-children", "--dept", cur, "-f", "json"], timeout=12)
        if kids is None:
            break
        any_ok = True
        items = (kids or {}).get("result") or []
        hit = next((k for k in items if str(k.get("deptName") or "") == seg), None)
        if hit is None:  # 名称不完全一致时做一次包含匹配
            hit = next((k for k in items if seg and seg in str(k.get("deptName") or "")), None)
        if hit is None:
            break
        cur = str(hit.get("deptId") or "")
        if not cur:
            break
        info = await run_dws_json(
            ["contact", "dept", "get-info", "--dept-id", cur, "-f", "json"], timeout=12)
        any_ok = any_ok or info is not None
        mgrs = ((info or {}).get("result") or {}).get("deptManagers") or []
        for m in mgrs[:2]:
            if isinstance(m, dict):
                nm = str(m.get("name") or "").strip()
                uid = str(m.get("userid") or m.get("userId") or "").strip()
                if nm:
                    chain.append((seg, nm, uid))
    if not segs and dept_id:
        info = await run_dws_json(
            ["contact", "dept", "get-info", "--dept-id", dept_id, "-f", "json"], timeout=12)
        any_ok = any_ok or info is not None
        for m in (((info or {}).get("result") or {}).get("deptManagers") or [])[:2]:
            if isinstance(m, dict):
                nm = str(m.get("name") or "").strip()
                uid = str(m.get("userid") or m.get("userId") or "").strip()
                if nm:
                    chain.append((str(dept.get("deptName") or ""), nm, uid))
    if any_ok:  # 失败时不要缓存空结果，避免 10 分钟内都查不到
        CACHE.set(ck, chain, 600)
    return chain


async def _augment_leader(text: str, profile: dict) -> str:
    """直属主管为空时，用部门负责人链兜底，给出可执行的答案而不是「查不到」"""
    if _pick(profile, "orgMasterDisplayName", "orgMasterUserId", "leaderName", "leaderId"):
        return text
    depts = profile.get("depts")
    chain = await _dept_manager_chain(depts[0]) if isinstance(depts, list) and depts else []
    if chain:
        level, name, uid = chain[-1]
        text += (f"\n直属主管：钉钉通讯录未维护；所属「{level}」负责人：{name}"
                 + (f"（userId: {uid}）" if uid else ""))
        if len(chain) > 1:
            l2, n2, i2 = chain[-2]
            if (l2, n2) != (level, name):
                text += f"\n上一级「{l2}」负责人：{n2}" + (f"（userId: {i2}）" if i2 else "")
    else:
        text += "\n直属主管：钉钉通讯录未维护（且未找到可用的部门负责人）"
    return text


def _format_candidates(data) -> str:
    """重名/多人匹配时，列出候选供模型区分"""
    rows = []
    for lst in _find_lists(data):
        for p in lst:
            if not isinstance(p, dict):
                continue
            name = str(_pick(p, "name", "nick", "userName", "orgUserName") or "").strip()
            if not name:
                continue
            bits = [name]
            title = _pick(p, "title", "position", "orgTitle")
            if title:
                bits.append(str(title))
            dept = _pick(p, "deptName", "department")
            if dept:
                bits.append(str(dept))
            rows.append("- " + " | ".join(bits))
    return "\n".join(dict.fromkeys(rows[:6]))


async def _tool_user_detail(args: dict, ctx: dict) -> str:
    """查某人完整公开档案（部门/职位/直属主管/角色）。
    不传 name/user_id = 查当前提问者本人；查主管链时可用返回的 userId 继续查上一级。"""
    name = (args.get("name") or "").strip()
    uid = (args.get("user_id") or "").strip()
    if not name and not uid:
        # “我的主管是谁”：优先按提问者昵称解析（兼容「Alice（李四）」这类昵称）
        raw_sender = str(ctx.get("sender") or "").strip()
        cands = []
        m = re.search(r"[（(]([^（）()]+)[）)]", raw_sender)
        if m:
            cands.append(m.group(1).strip())
        base = re.split(r"[（(]", raw_sender)[0].strip()
        if base:
            cands.append(base)
        for cand in dict.fromkeys(c for c in cands if c):
            data = await run_dws_json(["contact", "+lookup", "--name", cand, "-f", "json"], timeout=45)
            prof = ((data or {}).get("data") or {}).get("profile")
            if isinstance(prof, dict) and prof:
                return await _augment_leader(_format_profile(prof), prof)
            cand_lines = _format_candidates(data) if data else ""
            if cand_lines:
                return f"「{cand}」匹配到多人，请确认是哪一位（可继续用 name 精确查询）：\n{cand_lines}"
        # 昵称解析不到时，只有确认当前登录账号就是提问者，才回退到 get-self
        data = await run_dws_json(["contact", "user", "get-self", "-f", "json"], timeout=30)
        model, is_admin = _contact_model(data)
        self_name = str(_pick(model, "orgUserName", "name", "nick") or "")
        if model and any(c and (c in self_name or self_name in c) for c in cands):
            return await _augment_leader(_format_profile(model, is_admin), model)
        return ("通讯录里没找到你的档案：群昵称可能与钉钉实名不一致，"
                "可以用「查一下 你的姓名 的主管」告诉我姓名。")
    if name:
        for cand in _query_candidates(name):
            data = await run_dws_json(["contact", "+lookup", "--name", cand, "-f", "json"], timeout=45)
            prof = ((data or {}).get("data") or {}).get("profile")
            if isinstance(prof, dict) and prof:
                return await _augment_leader(_format_profile(prof), prof)
            cand_lines = _format_candidates(data) if data else ""
            if cand_lines:
                return f"「{cand}」匹配到多人，请确认是哪一位（可继续用 name 精确查询）：\n{cand_lines}"
        return f"没有找到「{name}」的通讯录档案（可能不在同一组织或无权限）"
    data = await run_dws_json(["contact", "user", "get", "--ids", uid, "-f", "json"], timeout=30)
    model, is_admin = _contact_model(data)
    if model:
        return await _augment_leader(_format_profile(model, is_admin), model)
    return f"没有找到 userId={uid} 的档案（可能不在同一组织或无权限）"


def _parse_people_from_text(obs: str) -> list[dict]:
    """从「- 姓名 | 职位: X | 部门: Y」结果里还原人员，供下一轮「他们」引用"""
    people = []
    for line in (obs or "").splitlines():
        if not line.startswith("- "):
            continue
        parts = [p.strip() for p in line[2:].split("|")]
        if not parts or not parts[0]:
            continue
        person = {"name": parts[0]}
        for p in parts[1:]:
            m = re.match(r"职位[:：]\s*(.+)", p)
            if m:
                person["title"] = m.group(1).strip()
            m = re.match(r"部门[:：]\s*(.+)", p)
            if m:
                person["dept"] = m.group(1).strip()
        people.append(person)
    return people


def _person_in_names(person: str, names: list[str]) -> bool:
    """姓名匹配：兼容「Bob（张三）」与「张三」两种写法"""
    variants = _name_variants(person) or {person}
    for v in variants:
        nv = _norm_text(v)
        if not nv:
            continue
        for cand in names:
            nc = _norm_text(cand)
            if nc and (nv in nc or nc in nv):
                return True
    return False


async def _lookup_profile_by_name(name: str, deadline: float | None = None) -> dict:
    try:
        budget = max(5.0, min(20.0, _remaining(deadline)))
        data = await asyncio.wait_for(
            run_dws_json(["contact", "+lookup", "--name", _name_query(name), "-f", "json"],
                         timeout=30),
            timeout=budget)
    except Exception:
        return {}
    prof = ((data or {}).get("data") or {}).get("profile")
    return prof if isinstance(prof, dict) else {}


def _format_contact_lines(people: list[dict], profiles: dict[str, dict],
                          include_private: bool = True) -> list[str]:
    """只输出通讯录真实返回的字段；手机号/邮箱为空就不写，绝不编造。

    include_private=False 时只给姓名/职位/部门，供非 owner 管理员在群内查看，
    邮箱/工号/userId 等敏感字段不外发。
    """
    lines = []
    for p in people[:20]:
        name = str(_pick(p, "name", "userName", "nick"))
        prof = profiles.get(name) or {}
        title = _pick(prof, "orgTitle", "title") or _pick(p, "title")
        depts = prof.get("depts") if isinstance(prof.get("depts"), list) else []
        dept = " / ".join(
            str(d.get("deptName")) for d in depts
            if isinstance(d, dict) and d.get("deptName"))
        dept = dept or _pick(p, "dept")
        job = _pick(prof, "jobNumber")
        email = _pick(prof, "orgAuthEmail", "email")
        uid = _pick(prof, "orgUserId", "userId") or _pick(p, "userId", "orgUserId")
        bits = [name]
        if title:
            bits.append(f"职位: {title}")
        if dept:
            bits.append(f"部门: {dept}")
        if include_private and job:
            bits.append(f"工号: {job}")
        if include_private and email:
            bits.append(f"邮箱: {email}")
        if include_private and uid:
            bits.append(f"userId: {uid}")
        lines.append("- " + " | ".join(bits))
    return lines


async def _dept_member_count(dept_id: str) -> int | None:
    """部门人数（memberCount 含子部门递归合计）"""
    data = await run_dws_json(
        ["contact", "dept", "get-info", "--dept-id", str(dept_id), "-f", "json"], timeout=15)
    if not isinstance(data, dict):
        return None
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    try:
        return int(res.get("memberCount"))
    except (TypeError, ValueError):
        return None


async def _search_people_by_title(keyword: str) -> list[dict]:
    """按关键词搜人（钉钉会匹配职位），返回带 _title 的候选"""
    data = await run_dws_json(
        ["contact", "user", "search", "--query", keyword, "-f", "json"], timeout=20)
    people: list[dict] = []
    if not isinstance(data, dict):
        return people
    for lst in _find_lists(data.get("data") or data):
        for p in lst:
            if not isinstance(p, dict):
                continue
            name = str(_pick(p, "name", "nick", "userName")).strip()
            if not name:
                continue
            item = dict(p)
            item["_title"] = _strip_highlight(_pick(p, "title", "position"))
            people.append(item)
    return people


async def _find_role_members_in_dept(dept: str, role: str, gender: str = "") -> dict:
    """部门内按职位取人：部门列表常不带职位，需用职位搜索结果与部门成员取交集。

    gender 非空时只保留登记为该性别的人（性别未知的保留，宁多勿漏，由上层说明）。
    """
    resolved = await _resolve_dept_target(dept)
    if isinstance(resolved, str):
        return {"error": resolved, "dept_name": dept, "members": []}
    dept_id, dept_name = resolved
    dept_data = await _collect_dept_members(dept_id)
    dept_members = dept_data["all"]
    if not dept_members:
        return {"error": f"「{dept_name}」暂无成员", "dept_name": dept_name, "members": []}

    role_key = str(role or "").strip()
    keywords = [role_key] + list(_ROLE_ALIASES.get(role_key.lower(), []))
    found: dict[str, dict] = {}
    for kw in keywords:
        if not kw:
            continue
        for person in await _search_people_by_title(kw):
            name = str(_pick(person, "name", "nick", "userName") or "").strip()
            title = str(person.get("_title") or _pick(person, "title", "position") or "").strip()
            if not name or not title:
                continue
            if not any(k.lower() in title.lower() for k in keywords):
                continue
            if re.search(r"(助理|秘书|总助)", title) \
                    and not re.search(r"(助理|秘书|总助)", role_key):
                continue
            uid = str(_pick(person, "userId", "orgUserId") or "")
            matched = None
            for member in dept_members:
                member_uid = str(member.get("userId") or "")
                if (uid and member_uid == uid) or _person_in_names(name, [member["name"]]):
                    matched = member
                    break
            if not matched:
                continue
            # 性别未知的人保留（宁多勿漏），由上层说明「N 位性别未公开」；
            # 明确是异性才剔除。
            member_gender = (_person_gender(person, name)
                             or str(matched.get("gender") or ""))
            if gender and member_gender and member_gender != gender:
                continue
            key = str(matched.get("userId") or matched["name"])
            found[key] = {
                "name": matched["name"],
                "title": title or str(matched.get("title") or ""),
                "userId": str(matched.get("userId") or ""),
                "gender": member_gender,
            }
        if found:
            break
    members = list(found.values())
    unknown_gender = sum(1 for m in members if not m.get("gender")) if gender else 0
    return {"error": "", "dept_name": dept_name, "members": members,
            "unknown_gender": unknown_gender}
