# -*- coding: utf-8 -*-
"""长期记忆管理员审核台（P2，CLI 版）。

用法：
    python memory_cli.py list                 # 查看待审核候选（默认全部群）
    python memory_cli.py list --ns cidExample2==   # 只看某个群
    python memory_cli.py approve <候选ID> --by 张三
    python memory_cli.py reject <候选ID> --reason "表述不准确"
    python memory_cli.py atoms                # 查看已生效记忆
    python memory_cli.py atoms --all          # 含已替代
    python memory_cli.py journal -n 30        # 审计日志
    python memory_cli.py search 接口格式       # 搜索生效记忆
    python memory_cli.py add --content "..." --topic "..." --kind Decision --ns cidExample2==
"""
import argparse
import os
import sys

from dotenv import load_dotenv

from memory_store import KINDS, STATUS_CN, MemoryStore

load_dotenv()

DEFAULT_DB = os.getenv(
    "MEMORY_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.sqlite"))


def _ns(args) -> str:
    return (getattr(args, "ns", "") or os.getenv("MEMORY_NAMESPACE") or "").strip()


def _print_candidates(rows: list[dict]) -> None:
    if not rows:
        print("没有待审核候选。")
        return
    print(f"待审核候选：{len(rows)} 条")
    for r in rows:
        print("-" * 60)
        print(f"ID      : {r['id']}")
        print(f"群/空间 : {r['namespace']}")
        print(f"类型    : {r['kind']}    主题: {r['topic']}")
        print(f"内容    : {r['content']}")
        if r.get("scope"):
            print(f"适用范围: {r['scope']}")
        print(f"来源    : {r.get('source') or '-'}    提交人: {r.get('created_by') or '-'}"
              f"    时间: {r.get('created_at')}")


def _print_atoms(rows: list[dict]) -> None:
    if not rows:
        print("没有符合条件的记忆。")
        return
    print(f"记忆条目：{len(rows)} 条")
    for r in rows:
        state = STATUS_CN.get(r["status"], r["status"])
        print("-" * 60)
        print(f"ID      : {r['id']}    群/空间: {r['namespace']}")
        print(f"类型    : {r['kind']}    主题: {r['topic']}    状态: {state}")
        print(f"内容    : {r['content']}")
        if r.get("scope"):
            print(f"适用范围: {r['scope']}")
        print(f"更新时间: {r['updated_at']}"
              + (f"    已替代为: {r['superseded_by']}" if r.get("superseded_by") else ""))


def _print_journal(rows: list[dict]) -> None:
    if not rows:
        print("暂无审计记录。")
        return
    for r in rows:
        print(f"[{r['created_at']}] {r['action']:<16} atom/cand={r['atom_id'] or '-'}"
              f" actor={r['actor'] or '-'} reason={r['reason'] or '-'}")
        if r.get("before"):
            print(f"    before: {r['before']}")
        if r.get("after"):
            print(f"    after : {r['after']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="群级长期记忆审核台")
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite 路径（默认 MEMORY_DB_PATH）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="查看待审核候选")
    p_list.add_argument("--ns", default="")
    p_list.add_argument("--status", default="pending")
    p_list.add_argument("-n", "--limit", type=int, default=20)

    p_ok = sub.add_parser("approve", help="通过候选")
    p_ok.add_argument("cid")
    p_ok.add_argument("--by", default="admin")
    p_ok.add_argument("--reason", default="")

    p_no = sub.add_parser("reject", help="拒绝候选")
    p_no.add_argument("cid")
    p_no.add_argument("--by", default="admin")
    p_no.add_argument("--reason", default="")

    p_atoms = sub.add_parser("atoms", help="查看记忆条目")
    p_atoms.add_argument("--ns", default="")
    p_atoms.add_argument("--all", action="store_true", help="包含已替代条目")
    p_atoms.add_argument("-n", "--limit", type=int, default=50)

    p_journal = sub.add_parser("journal", help="查看审计日志")
    p_journal.add_argument("--ns", default="")
    p_journal.add_argument("-n", "--limit", type=int, default=20)

    p_search = sub.add_parser("search", help="搜索生效记忆")
    p_search.add_argument("query")
    p_search.add_argument("--ns", default="")
    p_search.add_argument("--kind", default="", choices=[""] + list(KINDS))
    p_search.add_argument("-n", "--limit", type=int, default=10)

    p_add = sub.add_parser("add", help="手工添加一条候选")
    p_add.add_argument("--content", required=True)
    p_add.add_argument("--topic", default="")
    p_add.add_argument("--kind", default="Fact", choices=list(KINDS))
    p_add.add_argument("--scope", default="")
    p_add.add_argument("--source", default="cli")
    p_add.add_argument("--by", default="admin")
    p_add.add_argument("--ns", default="")

    args = parser.parse_args(argv)
    store = MemoryStore(args.db)

    if args.cmd == "list":
        _print_candidates(store.candidates(_ns(args), args.status, args.limit))
    elif args.cmd == "approve":
        ok, msg = store.approve(args.cid, args.by, args.reason)
        print(("OK  " if ok else "FAIL ") + msg)
        return 0 if ok else 1
    elif args.cmd == "reject":
        ok, msg = store.reject(args.cid, args.by, args.reason)
        print(("OK  " if ok else "FAIL ") + msg)
        return 0 if ok else 1
    elif args.cmd == "atoms":
        status = "" if args.all else "active"
        _print_atoms(store.atoms(_ns(args), status, args.limit))
    elif args.cmd == "journal":
        _print_journal(store.journal(_ns(args), args.limit))
    elif args.cmd == "search":
        rows = store.recall(_ns(args), args.query, args.limit, args.kind or None)
        _print_atoms(rows)
    elif args.cmd == "add":
        ns = _ns(args)
        if not ns:
            print("缺少 --ns（或在 .env 配置 MEMORY_NAMESPACE）")
            return 1
        cid, created = store.save_candidate(
            ns, args.kind, args.topic, args.content, args.scope, args.source, args.by)
        print(f"候选 {cid} " + ("已创建，等待审核" if created else "已存在（未重复创建）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
