# -*- coding: utf-8 -*-
"""全公司成员只读快照（受控类型化数据能力，供 contacts scope=org_members 使用）。

为什么需要它
------------
全公司 200+ 个部门逐个 list-children/list-members 会超过 90 秒工具预算（t74c6d5ac），
逐部门 ReAct 轮询又会耗尽轮次；但「全公司名单/全员统计/姓名笔画」这类需求确实需要
一次拿到完整名单。这里把耗时采集放到后台构建并落本地只读快照，工具查询只读缓存、
秒级返回；只在快照完整（所有部门遍历/成员接口都成功）时对外提供，避免用残缺名单
冒充全员（I4）。

边界
----
- 只取公开姓名字段（name），不落手机号/邮箱/身份证等隐私字段；
- 缓存文件走 state_path("org_roster.json")，可通过 ORG_ROSTER_CACHE 覆盖；
- 只读 DWS 通讯录接口，不写任何远端数据；
- 构建失败/不完整不覆盖已有完整快照；后台循环按 TTL 刷新，查询无需等待。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.agent_core.state_paths import state_path
from app.integrations.dws_client import _pick, run_dws_json

ROOT_DEPT_ID = "1"
CACHE_FILENAME = "org_roster.json"
CACHE_ENV = "ORG_ROSTER_CACHE"
TTL_SECONDS = int(os.getenv("ORG_ROSTER_TTL_SECONDS", "21600") or 21600)
REFRESH_INTERVAL = int(os.getenv("ORG_ROSTER_REFRESH_INTERVAL_SECONDS", "1800") or 1800)
BUILD_TIMEOUT_SECONDS = float(os.getenv("ORG_ROSTER_BUILD_TIMEOUT_SECONDS", "300") or 300)
CONCURRENCY = max(1, int(os.getenv("ORG_ROSTER_CONCURRENCY", "12") or 12))
MEMBER_BATCH = max(1, int(os.getenv("ORG_ROSTER_MEMBER_BATCH", "10") or 10))
MEMBER_CONCURRENCY = max(1, int(os.getenv("ORG_ROSTER_MEMBER_CONCURRENCY", "4") or 4))
RETRY_MAX = max(0, int(os.getenv("ORG_ROSTER_RETRY", "1") or 1))
MAX_DEPTS = max(1, int(os.getenv("ORG_ROSTER_MAX_DEPTS", "1000") or 1000))
ENABLED = os.getenv("ORG_ROSTER_ENABLED", "1") != "0"

_BUILDING = False


def cache_path() -> Path:
    return state_path(CACHE_FILENAME, CACHE_ENV)


def load_snapshot() -> dict | None:
    """读取完整快照；文件缺失/损坏/不完整返回 None（绝不返回半份名单）。"""
    path = cache_path()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("complete") is not True:
        return None
    names = data.get("names")
    if not isinstance(names, list) or not names:
        return None
    if not all(isinstance(x, str) and x.strip() for x in names):
        return None
    return data


def snapshot_age_seconds(data: dict | None, now: float | None = None) -> float:
    if not isinstance(data, dict):
        return float("inf")
    try:
        ts = float(data.get("built_at") or 0.0)
    except (TypeError, ValueError):
        return float("inf")
    return max(0.0, (time.time() if now is None else now) - ts)


def is_fresh(data: dict | None, now: float | None = None) -> bool:
    return snapshot_age_seconds(data, now) < TTL_SECONDS


def _write_snapshot(payload: dict) -> None:
    path = cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        print(f"[ORG-ROSTER] 写入快照失败: {exc}")


async def _retry_json(args: list[str], *, timeout: int = 45) -> dict | None:
    data = None
    for attempt in range(RETRY_MAX + 1):
        data = await run_dws_json(args, timeout=timeout)
        if isinstance(data, dict) and not data.get("error") and data.get("success") is not False:
            return data
        if attempt < RETRY_MAX:
            await asyncio.sleep(0.5 * (attempt + 1))
    return None


async def _fetch_children(dept_id: str) -> tuple[list[dict], bool]:
    data = await _retry_json(
        ["contact", "dept", "list-children", "--ids", str(dept_id), "-f", "json"])
    if not isinstance(data, dict):
        return [], False
    items = data.get("result") if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = items.get("deptList") or items.get("children") or []
    if not isinstance(items, list):
        return [], True
    out = []
    for d in items:
        if isinstance(d, dict) and d.get("deptId"):
            out.append({"deptId": str(d["deptId"]),
                        "name": str(d.get("deptName") or "")})
    return out, True


def _parse_members(data: Any) -> list[dict]:
    if not isinstance(data, dict):
        return []
    inner = data.get("result", data)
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
        uid = _pick(info, "userId", "userid") or _pick(m, "userId", "")
        if not name:
            continue
        out.append({"name": str(name).strip(), "userId": str(uid or "")})
    return out


async def _fetch_members_batch(dept_ids: list[str]) -> tuple[list[dict], bool]:
    data = await _retry_json(
        ["contact", "dept", "list-members", "--depts",
         ",".join(str(x) for x in dept_ids), "-f", "json"])
    if not isinstance(data, dict):
        return [], False
    return _parse_members(data), True


async def _fetch_members_for_depts(dept_ids: list[str]) -> tuple[list[dict], list[str]]:
    """批量拉多个部门直属成员；批量失败时回退逐部门，仍失败记入 failed。"""
    sem = asyncio.Semaphore(MEMBER_CONCURRENCY)
    failed: list[str] = []
    members: list[dict] = []
    chunks = [dept_ids[i:i + MEMBER_BATCH]
              for i in range(0, len(dept_ids), MEMBER_BATCH)]

    async def one(ids: list[str]) -> tuple[list[dict], list[str]]:
        async with sem:
            got, ok = await _fetch_members_batch(ids)
            if ok:
                return got, []
            rows: list[dict] = []
            bad: list[str] = []
            for did in ids:
                data = await _retry_json(
                    ["contact", "dept", "list-members", "--ids", did, "-f", "json"])
                if not isinstance(data, dict):
                    bad.append(did)
                    continue
                rows.extend(_parse_members(data))
            return rows, bad

    results = await asyncio.gather(*(one(c) for c in chunks), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            failed.append("batch_exception")
            continue
        rows, bad = result
        members.extend(rows)
        failed.extend(bad)
    return members, failed


async def _collect_tree() -> tuple[list[str], list[str], bool]:
    """BFS 遍历全部部门 ID；返回 (dept_ids, errors, truncated)。"""
    started = time.monotonic()
    deadline = started + max(10.0, BUILD_TIMEOUT_SECONDS)
    seen: set[str] = {ROOT_DEPT_ID}
    dept_ids: list[str] = []
    errors: list[str] = []
    truncated = False
    queue: asyncio.Queue[str] = asyncio.Queue()
    await queue.put(ROOT_DEPT_ID)
    sem = asyncio.Semaphore(CONCURRENCY)

    async def worker() -> None:
        nonlocal truncated
        while True:
            try:
                did = await queue.get()
            except asyncio.CancelledError:
                return
            try:
                if truncated or time.monotonic() >= deadline or len(dept_ids) >= MAX_DEPTS:
                    truncated = True
                    continue
                async with sem:
                    kids, ok = await _fetch_children(did)
                dept_ids.append(did)
                if not ok:
                    errors.append(f"children:{did}")
                    continue
                for k in kids:
                    kid = str(k.get("deptId") or "").strip()
                    if kid and kid not in seen and len(seen) < MAX_DEPTS:
                        seen.add(kid)
                        await queue.put(kid)
            finally:
                queue.task_done()

    workers = [asyncio.create_task(worker()) for _ in range(CONCURRENCY)]
    try:
        await queue.join()
    finally:
        for w in workers:
            w.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    return dept_ids, errors, truncated


async def build_snapshot() -> dict | None:
    """构建全公司完整快照（约 1-2 分钟）；不完整不写缓存，返回 None。"""
    started = time.monotonic()
    print("[ORG-ROSTER] 开始构建全公司成员快照…")
    dept_ids, child_errors, truncated = await _collect_tree()
    if truncated:
        print(f"[ORG-ROSTER] 部门遍历超时/超限：depts={len(dept_ids)} "
              f"errors={len(child_errors)}")
        return None
    members, member_errors = await _fetch_members_for_depts(dept_ids)
    if child_errors or member_errors:
        print(f"[ORG-ROSTER] 快照不完整，不写缓存：child_errors={len(child_errors)} "
              f"member_errors={len(member_errors)}")
        return None
    users: dict[str, str] = {}
    for m in members:
        name = str(m.get("name") or "").strip()
        uid = str(m.get("userId") or "").strip()
        if not name:
            continue
        key = uid or name
        users.setdefault(key, name)
    names = sorted(set(users.values()))
    if not names:
        print("[ORG-ROSTER] 未收集到任何成员，构建失败")
        return None
    elapsed = time.monotonic() - started
    payload = {
        "complete": True,
        "built_at": time.time(),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "dept_count": len(dept_ids),
        "member_count": len(names),
        "names": names,
        "elapsed_seconds": round(elapsed, 2),
    }
    _write_snapshot(payload)
    print(f"[ORG-ROSTER] 快照完成：{len(names)} 人 / {len(dept_ids)} 部门，"
          f"耗时 {elapsed:.1f}s")
    return payload


async def ensure_fresh(*, force: bool = False) -> dict | None:
    """确保缓存存在且新鲜；同一进程内单飞构建，返回可用快照或 None。"""
    global _BUILDING
    current = load_snapshot()
    if not force and is_fresh(current):
        return current
    if _BUILDING:
        return current
    _BUILDING = True
    try:
        fresh = await build_snapshot()
        return fresh or current
    finally:
        _BUILDING = False


async def roster_loop() -> None:
    """后台常驻：启动后预热，此后按 TTL 刷新（失败不覆盖旧完整快照）。"""
    if not ENABLED:
        return
    print(f"[ORG-ROSTER] 后台快照已启用 ttl={TTL_SECONDS}s "
          f"interval={REFRESH_INTERVAL}s")
    while True:
        try:
            await ensure_fresh()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 后台采集失败下次再试
            print(f"[ORG-ROSTER] 刷新失败: {type(exc).__name__}: {exc}")
        await asyncio.sleep(max(60, REFRESH_INTERVAL))


def status() -> dict:
    data = load_snapshot()
    if not data:
        return {"ready": False, "cache_path": str(cache_path())}
    return {
        "ready": True,
        "cache_path": str(cache_path()),
        "member_count": len(data.get("names") or []),
        "dept_count": data.get("dept_count"),
        "updated_at": data.get("updated_at"),
        "age_seconds": round(snapshot_age_seconds(data), 1),
        "fresh": is_fresh(data),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="全公司成员快照缓存")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("build", help="强制构建快照（只读 DWS）")
    sub.add_parser("status", help="查看缓存状态")
    args = parser.parse_args(argv)
    if args.cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "build":
        started = time.monotonic()
        snap = asyncio.run(ensure_fresh(force=True))
        print(json.dumps({
            "ok": bool(snap),
            "member_count": len((snap or {}).get("names") or []),
            "dept_count": (snap or {}).get("dept_count"),
            "elapsed_seconds": round(time.monotonic() - started, 1),
            "cache_path": str(cache_path()),
        }, ensure_ascii=False, indent=2))
        return 0 if snap else 2
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())