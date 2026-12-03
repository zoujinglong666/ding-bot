# -*- coding: utf-8 -*-
"""群级长期记忆（P1/P2）离线用例：候选审核、冲突替代、Journal、召回与工具门禁。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb
from memory_store import MemoryStore


def run(coro):
    return asyncio.run(coro)


def _store(tmp_path) -> MemoryStore:
    return MemoryStore(str(tmp_path / "memory.sqlite"))


def test_candidate_approve_then_recall(tmp_path):
    store = _store(tmp_path)
    cid, created = store.save_candidate(
        "g1", "Decision", "v2接口格式", "v2 新接口用 JSON，旧接口保持原样",
        scope="仅 v2 新接口", actor="邹京龙")
    assert created is True
    assert store.recall("g1", "接口格式") == []  # 候选未审核前不生效
    ok, msg = store.approve(cid, "admin")
    assert ok and "已生效" in msg
    rows = store.recall("g1", "v2 接口")
    assert len(rows) == 1 and rows[0]["kind"] == "Decision"
    assert "旧接口保持原样" in rows[0]["content"]
    # 其他群不可见
    assert store.recall("g2", "接口") == []
    store.close()


def test_conflict_supersedes_and_journal(tmp_path):
    store = _store(tmp_path)
    c1, _ = store.save_candidate("g1", "Decision", "上线时间", "本周五上线")
    store.approve(c1, "admin")
    c2, _ = store.save_candidate("g1", "Decision", "上线时间", "下周一上线")
    ok, msg = store.approve(c2, "admin", "计划调整")
    assert ok and "旧结论已标记为已替代" in msg
    active = store.atoms("g1")
    assert len(active) == 1 and active[0]["content"] == "下周一上线"
    superseded = store.atoms("g1", status="superseded")
    assert len(superseded) == 1 and superseded[0]["content"] == "本周五上线"
    actions = [j["action"] for j in store.journal("g1")]
    assert "approve" in actions and "supersede" in actions
    store.close()


def test_duplicate_candidate_and_identical_approve(tmp_path):
    store = _store(tmp_path)
    c1, created1 = store.save_candidate("g1", "Fact", "值班", "周三张三值班")
    c2, created2 = store.save_candidate("g1", "Fact", "值班", "周三张三值班")
    assert created1 is True and created2 is False and c1 == c2
    store.approve(c1, "admin")
    c3, _ = store.save_candidate("g1", "Fact", "值班", "周三张三值班")
    ok, msg = store.approve(c3, "admin")
    assert ok and "未重复创建" in msg
    assert len(store.atoms("g1")) == 1
    store.close()


def test_reject_candidate(tmp_path):
    store = _store(tmp_path)
    cid, _ = store.save_candidate("g1", "Preference", "称呼", "叫大家老板")
    ok, msg = store.reject(cid, "admin", "不合适")
    assert ok and "已拒绝" in msg
    assert store.atoms("g1") == []
    assert store.candidates("g1", status="rejected")[0]["id"] == cid
    store.close()


def test_memory_tools_flow(monkeypatch, tmp_path):
    monkeypatch.setattr(rb, "_MEMORY_STORE", _store(tmp_path))
    ctx = {"chat_id": "g1", "sender": "邹京龙", "sender_id": "u1"}
    msg = run(rb._tool_memory_save({
        "content": "v2 新接口用 JSON，旧接口保持原样",
        "topic": "v2接口格式", "kind": "decision", "scope": "仅 v2 新接口",
    }, ctx))
    assert "待审核" in msg and "memory_cli.py approve" in msg
    assert "暂无" in run(rb._tool_memory_search({"query": "接口"}, ctx))
    cid = msg.split("id=")[1].split("，")[0]
    rb.get_memory().approve(cid, "admin")
    out = run(rb._tool_memory_search({"query": "接口格式"}, ctx))
    assert "JSON" in out and "仅 v2 新接口" in out


def test_memory_recall_injected_into_prompt(monkeypatch, tmp_path):
    store = _store(tmp_path)
    cid, _ = store.save_candidate("gctx", "Decision", "接口格式", "v2 新接口用 JSON")
    store.approve(cid, "admin")
    monkeypatch.setattr(rb, "_MEMORY_STORE", store)
    sys_text = rb.build_messages("gctx", "邹京龙", "我们的接口格式是什么")[0]["content"]
    assert "本群长期记忆" in sys_text and "v2 新接口用 JSON" in sys_text


def test_memory_save_is_admin_only():
    assert "memory_save" in rb.OWNER_ONLY_TOOLS
    assert "memory_search" not in rb.OWNER_ONLY_TOOLS
    assert "memory_save" not in rb._planner_catalog(True)  # 写操作不进初始计划
    assert "memory_search" in rb._planner_catalog(True)
