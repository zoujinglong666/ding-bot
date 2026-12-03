# -*- coding: utf-8 -*-
"""日志候选案例挖掘：只产候选，人工审核后才进基线。"""
import json
import os
import sys

EVALS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals")
sys.path.insert(0, EVALS_DIR)

import case_miner  # noqa: E402

LOG = """[MSG] 邹京龙@vk: 查昨天最后一次失败的构建
[EVT] 智能小助手@vk: '查到构建 #142 失败'
[MSG] 邹京龙@vk: 你们两个谁强 ，如果现在这里是笑傲江湖 你们两个分别是谁
[EVT] 智能小助手@vk: '需要先查通讯录'
[MSG] 邹京龙@vk: 查昨天最后一次失败的构建
[EVT] 智能小助手@vk: '重复问题'
"""


def test_mine_log_pairs_questions_with_answers(tmp_path):
    path = tmp_path / "bot.log"
    path.write_text(LOG, encoding="utf-8")
    candidates = case_miner.mine_log(str(path), limit=10)
    assert len(candidates) == 2
    assert candidates[0]["question"].startswith("查昨天最后一次失败的构建")
    assert candidates[0]["category"] == "构建排障"
    assert candidates[1]["question"].startswith("你们两个谁强")
    assert candidates[1]["category"] == "多轮追问"
    assert all(c["manual_review_required"] for c in candidates)


def test_promote_goes_to_review_queue_only(tmp_path, monkeypatch):
    cands = tmp_path / "candidates.json"
    review = tmp_path / "review.json"
    cands.write_text(json.dumps([{
        "id": "mined-test", "question": "查昨天最后一次失败的构建",
        "answer": "旧回答", "category": "构建排障",
    }], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(case_miner, "CANDIDATES_FILE", str(cands))
    monkeypatch.setattr(case_miner, "REVIEW_FILE", str(review))

    entry = case_miner.promote("mined-test", "构建排障", "holdout")
    assert entry and entry["status"] == "needs-annotation"
    assert entry["completion"] == {}
    saved = json.loads(review.read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["id"] == "mined-test"
    assert case_miner.load_candidates()[0]["status"] == "promoted"
