# -*- coding: utf-8 -*-
"""V2 跨轮状态：对象接续、用户隔离、投递锁定。"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from v2_task_state import TaskStore  # noqa: E402


def test_followup_uses_same_user_and_object():
    store = TaskStore(ttl_seconds=60)
    state = store.start("g1", "u1", "build_troubleshoot", "查昨天最后一次失败的构建")
    store.update(state, selected_object={"number": "142"})

    hit, turn = store.resolve_turn("g1", "u1", "把对应的提交也带上")
    assert turn == "followup" and hit is state
    assert hit.selected_object["number"] == "142"

    other, other_turn = store.resolve_turn("g1", "u2", "把对应的提交也带上")
    assert other_turn == "new" and other is None


def test_new_task_drops_old_object():
    store = TaskStore(ttl_seconds=60)
    first = store.start("g1", "u1", "build_troubleshoot", "查昨天最后一次失败的构建")
    store.update(first, selected_object={"number": "142"})
    second = store.start("g1", "u1", "build_troubleshoot", "查前天最后一次失败的构建")
    assert second is not first
    assert second.selected_object is None


def test_delivery_lock_prevents_duplicate():
    store = TaskStore(ttl_seconds=60)
    state = store.start("g1", "u1", "build_troubleshoot", "查昨天最后一次失败的构建")
    fp = hashlib.sha256(b"first").hexdigest()
    assert store.claim_delivery(state, fp) is True
    assert store.claim_delivery(state, fp) is False

    store.mark_delivery(state, "timeout", False)
    assert state.delivery["locked"] is True
    assert store.claim_delivery(state, hashlib.sha256(b"second").hexdigest()) is False

    store.mark_delivery(state, "已私聊发送成功", True)
    assert state.delivery["locked"] is False
    assert store.claim_delivery(state, hashlib.sha256(b"second").hexdigest()) is True


def test_expired_task_is_not_followup():
    store = TaskStore(ttl_seconds=-1)
    state = store.start("g1", "u1", "build_troubleshoot", "查昨天最后一次失败的构建")
    store.update(state, selected_object={"number": "142"})
    hit, turn = store.resolve_turn("g1", "u1", "把对应的提交也带上")
    assert hit is None and turn == "new"
