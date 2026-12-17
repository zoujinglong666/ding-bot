# -*- coding: utf-8 -*-
"""记忆系统端到端自动测试：模拟管理员 @机器人，跑完整链路但不刷群、不污染生产库。

用法：
    python -X utf8 scripts/test_memory_e2e.py              # 跑完自动删临时库
    python -X utf8 scripts/test_memory_e2e.py --keep-db    # 保留临时库，可用 python -m app.memory.memory_cli 检查
    python -X utf8 scripts/test_memory_e2e.py --db <路径>  # 指定已有库（会写入！）

说明：脚本会真实调用 LLM 做意图识别与工具选择（少量 token 成本），
但所有出站消息都被拦截打印，不会发到钉钉群。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmpdir = tempfile.TemporaryDirectory()
DB_PATH = str(Path(_tmpdir.name) / "memory.sqlite")
# get_memory() 在首次调用时读取该环境变量；必须在 import reply_bot 之前设好。
os.environ["MEMORY_DB_PATH"] = DB_PATH

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.runtime import reply_bot  # noqa: E402

CHAT_ID = "memory-e2e-test"
ADMIN_ID = (os.getenv("ADMIN_OPEN_DINGTALK_IDS") or "").split(";")[0].strip()

WRITE_QUESTIONS = [
    ("约定类", "记住：本群所有规则改动都要先问我确认", "应生效"),
    ("约定类", "记一下：我们组周报截止时间是每周五 18:00", "应生效"),
    ("偏好类", "记住：我偏好简洁回答", "应生效"),
    ("事实类", "记住：负责人是张三", "逐字锚定，应生效"),
    ("用户陈述", "记住：李四在我们部门", "原话陈述，应生效"),
]

RECALL_QUESTIONS = [
    ("约定召回", "上次说的周报截止时间是什么时候？"),
    ("偏好召回", "我有什么回答偏好？"),
    ("规则召回", "本群规则改动需要怎么确认？"),
]

RESULTS: list[tuple[str, str, str, str]] = []
CAPTURED: list[str] = []


async def _test_memory_guard(evt: dict) -> None:
    """直接构造「模型加戏」的 content，验证写入门禁会拒绝。"""
    forged = "李四是 CEO，工号 12345"
    ctx = {**evt, "chat_id": evt.get("conversation_id", ""),
           "question": "记住：李四在我们部门", "evidence": []}
    out = await reply_bot._tool_memory_save(
        {"content": forged, "kind": "Fact", "topic": "幻觉门禁测试"}, ctx)
    actual = "拒绝" if "被拒绝" in out else "生效"
    print(f"\n[门禁直测] 用户只说「李四在我们部门」，模型却写「{forged}」")
    print(f"  [机器人] {out}")
    RESULTS.append(("幻觉门禁", "模型加戏 content", "拒绝", actual))


async def _fake_send_reply(chat_id: str, text: str, *args: Any, **kwargs: Any) -> bool:
    CAPTURED.append(str(text))
    print(f"  [机器人] {str(text)[:220]}")
    return True


async def _run_round(evt: dict, question: str, label: str, expected: str = "") -> None:
    CAPTURED.clear()
    print(f"\n[用户] {question}")
    try:
        await reply_bot._handle_event_impl(evt, question)
    except Exception as exc:
        print(f"  [异常] {type(exc).__name__}: {exc}")
    if not CAPTURED:
        print("  [无回复] 检查日志中 [SKIP]/[MEMORY-GUARD] 等标记")
    answer = " ".join(CAPTURED)
    if "已直接生效" in answer or "已记下" in answer:
        actual = "生效"
    elif "被拒绝" in answer or "拒绝" in answer or "存不了" in answer:
        actual = "拒绝"
    elif answer:
        actual = "已回答"
    else:
        actual = "无回复"
    RESULTS.append((label, question, expected, actual))


def _print_store() -> None:
    store = reply_bot.get_memory()
    atoms = store._conn.execute(
        "SELECT kind, topic, content, status FROM atoms WHERE namespace=?",
        (CHAT_ID,)).fetchall()
    print(f"\n=== 记忆库快照（{len(atoms)} 条）===")
    for row in atoms:
        print(f"  [{row[3]}] {row[0]} / {row[1]}：{row[2]}")
    candidates = store._conn.execute(
        "SELECT kind, content, status FROM candidates WHERE namespace=?",
        (CHAT_ID,)).fetchall()
    print(f"=== 候选池（{len(candidates)} 条）===")
    for row in candidates:
        print(f"  [{row[2]}] {row[0]}：{row[1]}")
    store.close()
    reply_bot._MEMORY_STORE = None


async def main() -> None:
    parser = argparse.ArgumentParser(description="记忆系统端到端自动测试")
    parser.add_argument("--keep-db", action="store_true", help="保留临时记忆库")
    parser.add_argument("--db", default="", help="指定已有记忆库路径（会写入！）")
    args = parser.parse_args()

    global DB_PATH
    if args.db:
        DB_PATH = str(Path(args.db).resolve())
        os.environ["MEMORY_DB_PATH"] = DB_PATH
        reply_bot._MEMORY_STORE = None
    print(f"[E2E] 记忆库：{DB_PATH}")
    if not ADMIN_ID:
        print("[E2E] 警告：未配置 ADMIN_OPEN_DINGTALK_IDS，写入将进入待审核队列")

    evt = {"conversation_id": CHAT_ID, "sender": "邹京龙",
           "sender_open_dingtalk_id": ADMIN_ID}
    with patch.object(reply_bot, "send_reply", new=_fake_send_reply), \
            patch.object(reply_bot, "is_group_allowed", return_value=True):
        print("\n=== 第一轮：写入（约定类应先生效，事实类逐字校验，幻觉类应被拒）===")
        for label, question, expected in WRITE_QUESTIONS:
            await _run_round(evt, question, label, expected)
            await asyncio.sleep(0.4)

        print("\n=== 第二轮：召回（停一会儿再问，确认落库后能检索）===")
        await asyncio.sleep(1.0)
        for label, question in RECALL_QUESTIONS:
            await _run_round(evt, question, label, "召回正确")
            await asyncio.sleep(0.4)

        await _test_memory_guard(evt)

    print("\n" + "=" * 74)
    print(f"{'阶段':<10}{'预期':<12}{'实际':<10}问题")
    for label, question, expected, actual in RESULTS:
        print(f"{label:<10}{expected:<12}{actual:<10}{question[:34]}")
    print("=" * 74)

    _print_store()
    if args.keep_db or args.db:
        print(f"\n[E2E] 记忆库已保留：{DB_PATH}")
        print(f"可用：python -X utf8 -m app.memory.memory_cli atoms --ns {CHAT_ID}")
    else:
        print("\n[E2E] 临时库已清理；加 --keep-db 可保留供 CLI 检查")


if __name__ == "__main__":
    asyncio.run(main())
