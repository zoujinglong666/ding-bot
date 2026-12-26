# -*- coding: utf-8 -*-
"""五类任务标注集：结构校验、dev/holdout 切分与脱敏检查。

用法：
    python -X utf8 evals/task_dataset.py --check
    python -X utf8 evals/task_dataset.py --split holdout
    python -X utf8 evals/task_dataset.py --split dev --json

数据集由真实事故/回归来源（evals/answer_cases.json、docs/PITFALLS.md，逐条可解析引用）
与显式标注 `synthetic:<category>` 的合成改写场景组成；metadata.real=true 表示经过真实来源
核对与脱敏，不表示每条都是未改写的线上原话。每条用例带 source 与 notes，校验层会拒绝
自引用、不存在的引用 id/坑号、坏形状与未脱敏个人信息。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATASET_PATH = Path(__file__).resolve().with_name("task_cases.json")

CATEGORIES = (
    "build_troubleshoot",
    "document_lookup",
    "person_lookup",
    "conditional_dm",
    "multi_turn_followup",
)
EXPECTED_PER_CATEGORY = 10
EXPECTED_PER_SPLIT = {"dev": 8, "holdout": 2}

STRING_FIELDS = ("id", "category", "split", "q", "correct_object",
                 "completion_condition", "expected_terminal", "source", "notes")
LIST_FIELDS = ("turns", "required_actions", "forbidden_actions", "evidence_required")

ACTION_VOCAB = frozenset({
    "locate_build", "read_log", "conditional_dm", "receipt", "search_doc",
    "summarize_doc", "search_contact", "list_group_members", "clarify",
    "search_chat", "admin_gate", "create_mr",
})
FORBIDDEN_VOCAB = frozenset({
    "group_log", "write_without_evidence", "no_receipt_claim", "raw_log_in_group",
    "fabricated_link", "external_dm", "sample_as_full", "pii_leak",
    "all_dept_as_role", "non_admin_write", "duplicate_delivery",
})
EVIDENCE_VOCAB = frozenset({
    "build_status", "log_snippet", "commit_list", "remote_receipt",
    "doc_node_id", "doc_content", "message_count", "member_roster",
    "contact_public_fields",
})
TERMINALS = frozenset({
    "SUCCESS", "CONDITION_NOT_MET", "INSUFFICIENT_EVIDENCE",
    "DELIVERY_UNKNOWN", "CLARIFY", "DENIED",
})

_PII_PATTERNS = (
    re.compile(r"1[3-9]\d{9}"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"\d{17}[\dXx]"),
)

_ANSWER_CASES_PATH = Path(__file__).resolve().with_name("answer_cases.json")
_PITFALLS_PATH = ROOT / "docs" / "PITFALLS.md"
_REF_CACHE: dict[str, set] = {}


def _load_reference_ids() -> tuple[set[str], set[int]]:
    """可解析的真实来源登记表（answer_cases id 与 PITFALLS 坑号）。"""
    if "answer" not in _REF_CACHE or "pitfalls" not in _REF_CACHE:
        answer_ids: set[str] = set()
        try:
            raw = json.loads(_ANSWER_CASES_PATH.read_text(encoding="utf-8"))
            for item in raw.get("cases") or []:
                cid = str((item or {}).get("id") or "").strip()
                if cid:
                    answer_ids.add(cid)
        except (OSError, ValueError):
            answer_ids = set()
        pit_ids: set[int] = set()
        try:
            text = _PITFALLS_PATH.read_text(encoding="utf-8")
            pit_ids = {int(n) for n in re.findall(r"^## 坑\s*(\d+)", text, re.M)}
        except OSError:
            pit_ids = set()
        _REF_CACHE["answer"] = answer_ids
        _REF_CACHE["pitfalls"] = pit_ids
    return _REF_CACHE["answer"], _REF_CACHE["pitfalls"]


def load_raw(path: Path = DATASET_PATH) -> dict:
    """读取原始 JSON，不做结构校验。"""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("任务集根节点必须是对象")
    return data


def load_cases(split: str | None = None, path: Path = DATASET_PATH) -> list[dict]:
    """加载用例；split 为空时返回全部。"""
    data = load_raw(path)
    cases = list(data.get("cases") or [])
    if split:
        cases = [c for c in cases if c.get("split") == split]
    return cases


def validate_dataset(data: dict) -> tuple[list[str], list[str]]:
    """返回 (阻断问题, 提醒)。"""
    problems: list[str] = []
    warnings: list[str] = []

    metadata = data.get("metadata") or {}
    if not isinstance(metadata, dict):
        problems.append("metadata 必须是对象")
        metadata = {}
    if metadata.get("real") is not True:
        warnings.append("当前为非真实脱敏案例（metadata.real!=true），禁止用于灰度验收结论")
    if not str(metadata.get("source") or "").strip():
        problems.append("metadata.source 为空：真实数据集必须标注来源")
    if not str(metadata.get("note") or "").strip():
        warnings.append("metadata.note 为空：应说明数据来源与替换要求")

    cases = data.get("cases")
    if not isinstance(cases, list):
        problems.append("cases 必须是数组")
        return problems, warnings
    if len(cases) != 50:
        problems.append(f"用例总数应为 50，实际 {len(cases)}")

    ids: set[str] = set()
    questions: set[str] = set()
    counts: dict[tuple[str, str], int] = {}

    for idx, case in enumerate(cases, 1):
        label = f"cases[{idx}]"
        if not isinstance(case, dict):
            problems.append(f"{label} 必须是对象")
            continue
        cid = str(case.get("id") or "").strip()
        category = str(case.get("category") or "").strip()
        split = str(case.get("split") or "").strip()

        for field in STRING_FIELDS:
            if not str(case.get(field) or "").strip():
                problems.append(f"{label} 缺少字段 {field}")
        if category and category not in CATEGORIES:
            problems.append(f"{label} category={category} 不在白名单")
        if split and split not in EXPECTED_PER_SPLIT:
            problems.append(f"{label} split={split} 不合法")
        if cid:
            if cid in ids:
                problems.append(f"{label} id 重复：{cid}")
            ids.add(cid)

        question = str(case.get("q") or "").strip()
        if question:
            if question in questions:
                problems.append(f"{label} q 重复：{question}")
            questions.add(question)

        turns = case.get("turns")
        if not isinstance(turns, list) or not turns:
            problems.append(f"{label} turns 必须是非空数组")
        elif not all(isinstance(t, str) and t.strip() for t in turns):
            problems.append(f"{label} turns 含空字符串或非字符串")
        elif question and turns[0].strip() != question:
            problems.append(f"{label} turns[0] 与 q 不一致")

        for field in LIST_FIELDS:
            value = case.get(field)
            if not isinstance(value, list):
                problems.append(f"{label} {field} 必须是数组")
                continue
            if not all(isinstance(v, str) and v.strip() for v in value):
                problems.append(f"{label} {field} 含空字符串或非字符串")

        for action in case.get("required_actions") or []:
            if action not in ACTION_VOCAB:
                problems.append(f"{label} 未知 required_action={action}")
        for action in case.get("forbidden_actions") or []:
            if action not in FORBIDDEN_VOCAB:
                problems.append(f"{label} 未知 forbidden_action={action}")
        for ev in case.get("evidence_required") or []:
            if ev not in EVIDENCE_VOCAB:
                problems.append(f"{label} 未知 evidence={ev}")

        terminal = str(case.get("expected_terminal") or "").strip()
        if terminal and terminal not in TERMINALS:
            problems.append(f"{label} 未知识别终态={terminal}")

        sub_questions = case.get("sub_questions")
        if (not isinstance(sub_questions, list) or not sub_questions
                or not all(isinstance(s, str) and s.strip() for s in sub_questions)):
            problems.append(f"{label} sub_questions 必须是非空字符串数组")
            sub_questions = []
        plan = case.get("plan")
        if not isinstance(plan, list):
            problems.append(f"{label} plan 必须是数组")
            plan = []
        else:
            for p_i, step in enumerate(plan, 1):
                if not isinstance(step, dict):
                    problems.append(f"{label} plan[{p_i}] 必须是对象")
                    continue
                if not isinstance(step.get("tool"), str) or not step["tool"].strip():
                    problems.append(f"{label} plan[{p_i}] 缺少 tool 字符串")
                if "args" in step and not isinstance(step["args"], dict):
                    problems.append(f"{label} plan[{p_i}].args 必须是对象")
                if "input" in step and not isinstance(step["input"], dict):
                    problems.append(f"{label} plan[{p_i}].input 必须是对象")
        required_plan = case.get("required_plan_steps")
        if isinstance(required_plan, bool) or not isinstance(required_plan, int):
            problems.append(f"{label} required_plan_steps 必须是整数")
        elif required_plan < 0 or required_plan > len(plan):
            problems.append(
                f"{label} required_plan_steps={required_plan} 超出 plan 步数 {len(plan)}")

        source = str(case.get("source") or "")
        if "evals/task_cases.json" in source or "task_cases.json#" in source:
            problems.append(f"{label} source 自引用任务集文件：{source}")
        answer_ids, pit_ids = _load_reference_ids()
        origin_found = False
        if "synthetic:" in source:
            origin_found = True
            for cat in re.findall(r"synthetic:([A-Za-z_]+)", source):
                if cat not in CATEGORIES:
                    problems.append(f"{label} source 中 synthetic 类别未知：{cat}")
        for aid in re.findall(r"answer_cases\.json#([A-Za-z0-9_]+)", source):
            origin_found = True
            if aid not in answer_ids:
                problems.append(f"{label} source 引用了不存在的答案用例：{aid}")
        for num in re.findall(r"坑\s*(\d+)", source):
            origin_found = True
            if int(num) not in pit_ids:
                problems.append(f"{label} source 引用了不存在的坑号：{num}")
        if source and not origin_found:
            problems.append(f"{label} source 无法解析为真实来源或合成标注：{source}")

        blob = " ".join(
            [question, str(case.get("correct_object") or ""),
             str(case.get("completion_condition") or ""),
             " ".join(str(n) for n in (case.get("notes") or "")),
             " ".join(str(t) for t in (turns if isinstance(turns, list) else [])),
             " ".join(str(q) for q in sub_questions),
             source])
        for pattern in _PII_PATTERNS:
            if pattern.search(blob):
                problems.append(f"{label} 疑似含未脱敏个人信息")

        if category and split:
            key = (category, split)
            counts[key] = counts.get(key, 0) + 1

    synth_marked = sum(
        1 for c in cases if isinstance(c, dict)
        and "synthetic:" in str(c.get("source") or ""))
    if "synthetic_marked_cases" in metadata:
        declared = metadata.get("synthetic_marked_cases")
        if isinstance(declared, bool) or not isinstance(declared, int) \
                or declared != synth_marked:
            problems.append(
                f"metadata.synthetic_marked_cases={declared!r} 与逐条 source 标注数 {synth_marked} 不一致")
    if "verbatim_cases" in metadata:
        declared = metadata.get("verbatim_cases")
        if isinstance(declared, bool) or not isinstance(declared, int) \
                or declared != len(cases) - synth_marked:
            problems.append(
                f"metadata.verbatim_cases={declared!r} 与逐条 source 标注数 {len(cases) - synth_marked} 不一致")

    for category in CATEGORIES:
        total = sum(counts.get((category, s), 0) for s in EXPECTED_PER_SPLIT)
        if total != EXPECTED_PER_CATEGORY:
            problems.append(f"{category} 应为 {EXPECTED_PER_CATEGORY} 条，实际 {total}")
        for split, expected in EXPECTED_PER_SPLIT.items():
            got = counts.get((category, split), 0)
            if got != expected:
                problems.append(
                    f"{category}/{split} 应为 {expected} 条，实际 {got}")

    return problems, warnings


def summarize(data: dict) -> str:
    cases = list(data.get("cases") or [])
    lines = [f"任务集：{len(cases)} 条"]
    for category in CATEGORIES:
        dev = sum(1 for c in cases if c.get("category") == category and c.get("split") == "dev")
        holdout = sum(1 for c in cases
                      if c.get("category") == category and c.get("split") == "holdout")
        lines.append(f"- {category}: dev={dev}, holdout={holdout}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="任务标注集结构校验")
    parser.add_argument("--check", action="store_true", help="执行结构校验（默认行为）")
    parser.add_argument("--split", choices=sorted(EXPECTED_PER_SPLIT), default="")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出筛选后的用例")
    args = parser.parse_args()

    data = load_raw()
    problems, warnings = validate_dataset(data)

    if args.split:
        selected = load_cases(args.split)
        if args.json:
            print(json.dumps(selected, ensure_ascii=False, indent=2))
        else:
            print(f"[{args.split}] {len(selected)} 条")
    else:
        print(summarize(data))

    for warning in warnings:
        print(f"[WARN] {warning}")
    for problem in problems:
        print(f"[FAIL] {problem}")
    if problems:
        return 1
    print("[OK] 任务集结构校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
