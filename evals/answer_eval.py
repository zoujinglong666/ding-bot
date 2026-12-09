# -*- coding: utf-8 -*-
"""答案级评测：把度量从「意图标签准确率」换成「答案事实与跑题」。

对标做法
--------
OpenAI Evals / graders
  - 能确定性判的（string_check / 存在性 / 禁止项）绝不用模型判；
  - 只有语义判断才上 llm_judge，且 rubric 固定、可复现；
  - 用例写成数据（数据集 + 判据），而不是写成断言分散在代码里。
Anthropic 的 agent 评测实践
  - 黄金集由真实失败回填（每起事故一条），不是拍脑袋造题；
  - 负面用例（must_not）与正面用例同等重要，跑题/编造是最高优先级错误；
  - 先代码判分 → 再 LLM 判分 → 最后人工抽检，三层逐级放宽。

指标（只有五个，避免自造 KPI）
-----------------------------
fact_hit_rate        must_facts 命中数 / 总数
forbidden_rate       must_not 命中数 / 总数（关键指标，目标 0）
coverage_rate        must_cover 全部覆盖的用例占比
abstain_accuracy     expect_abstain 与实际是否弃权一致的比例
pass_rate            所有断言全过的用例占比
"""
from __future__ import annotations

import json
import os
import re
import unicodedata

_HERE = os.path.dirname(os.path.abspath(__file__))
CASES_FILE = os.path.join(_HERE, "answer_cases.json")

# 弃权表达（用户视角的「没查/不确定」），用于 abstain 判定
_ABSTAIN_RE = re.compile(
    r"(没查到|查不到|没有查到|找不到|暂无|没有相关|无法确认|无法回答|不确定|"
    r"没抽到|没抽不出|没有依据|没有足够|不编|不猜|"
    r"没有检测到|没有找到|没找到|抱歉|暂时没有|需要你确认|换个问法)")


def normalize(text: str) -> str:
    """全角转半角 + 去空白 + ASCII 小写，避免格式差异造成假阴性。"""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"\s+", "", s)
    return s.lower()


def contains(answer: str, needle: str) -> bool:
    return bool(needle) and normalize(needle) in normalize(answer)


def group_hit(answer: str, group: list[str]) -> bool:
    """组内任一命中即算命中（人名/术语的同义写法）。"""
    return any(contains(answer, n) for n in group or [])


def is_abstained(answer: str) -> bool:
    return bool(_ABSTAIN_RE.search(str(answer or "")))


def check_case(case: dict, answer: str) -> dict:
    """对单条用例判分，返回可直接进报告的明细。"""
    text = str(answer or "")
    missing_facts = [g for g in case.get("must_facts") or [] if not group_hit(text, g)]
    violations = [n for n in case.get("must_not") or [] if contains(text, n)]
    missing_cover = [g for g in case.get("must_cover") or [] if not group_hit(text, g)]
    abstained = is_abstained(text)
    expect_abstain = case.get("expect_abstain")

    verdict = "pass"
    if violations:
        verdict = "fail_forbidden"       # 跑题/编造优先暴露
    elif missing_facts:
        verdict = "fail_facts"
    elif missing_cover:
        verdict = "fail_coverage"
    elif expect_abstain is True and not abstained:
        verdict = "fail_should_abstain"
    elif expect_abstain is False and abstained and not text.strip():
        verdict = "fail_empty"

    return {
        "id": case.get("id"),
        "verdict": verdict,
        "missing_facts": missing_facts,
        "violations": violations,
        "missing_cover": missing_cover,
        "abstained": abstained,
        "expect_abstain": expect_abstain,
        "fact_total": len(case.get("must_facts") or []),
        "fact_missed": len(missing_facts),
        "forbidden_total": len(case.get("must_not") or []),
        "forbidden_hit": len(violations),
    }


def evaluate(cases: list[dict], answers: dict[str, str]) -> dict:
    """对一批答复算五个指标。answers 形如 {case_id: answer}。"""
    details = []
    for case in cases:
        cid = case.get("id")
        if cid not in answers:
            continue
        details.append(check_case(case, answers[cid]))

    fact_total = sum(d["fact_total"] for d in details) or 1
    fact_hit = fact_total - sum(d["fact_missed"] for d in details)
    forbidden_total = sum(d["forbidden_total"] for d in details) or 1
    forbidden_hit = sum(d["forbidden_hit"] for d in details)
    coverage_cases = [d for d in details
                      if d["verdict"] != "fail_coverage" and d["missing_cover"] == []]
    abstain_cases = [d for d in details if d["expect_abstain"] is not None]
    abstain_ok = [d for d in abstain_cases
                  if (d["expect_abstain"] is True) == d["abstained"]]
    passed = [d for d in details if d["verdict"] == "pass"]

    return {
        "total": len(details),
        "pass_rate": round(len(passed) / len(details), 4) if details else 0.0,
        "fact_hit_rate": round(fact_hit / fact_total, 4),
        "forbidden_rate": round(forbidden_hit / forbidden_total, 4),
        "coverage_rate": (round(len(coverage_cases) / len(details), 4)
                          if details else 0.0),
        "abstain_accuracy": (round(len(abstain_ok) / len(abstain_cases), 4)
                             if abstain_cases else 1.0),
        "details": details,
    }


def load_cases(path: str | None = None) -> list[dict]:
    with open(path or CASES_FILE, "r", encoding="utf-8") as fh:
        return json.load(fh).get("cases") or []


def load_answers(path: str) -> dict[str, str]:
    answers: dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            answers[str(row.get("id"))] = str(row.get("answer") or "")
    return answers


def format_report(report: dict, title: str = "") -> str:
    lines = []
    if title:
        lines.append(title)
    lines.append(
        f"用例={report['total']} pass={report['pass_rate']:.2%} "
        f"事实命中={report['fact_hit_rate']:.2%} "
        f"禁止项违规={report['forbidden_rate']:.2%} "
        f"覆盖={report['coverage_rate']:.2%} "
        f"弃权准确={report['abstain_accuracy']:.2%}")
    for d in report["details"]:
        mark = "PASS" if d["verdict"] == "pass" else "FAIL"
        extra = []
        if d["violations"]:
            extra.append(f"违规={d['violations']}")
        if d["missing_facts"]:
            extra.append(f"缺事实={d['missing_facts']}")
        if d["missing_cover"]:
            extra.append(f"缺覆盖={d['missing_cover']}")
        if d["verdict"] == "fail_should_abstain":
            extra.append("应弃权未弃权")
        lines.append(f"  [{mark}] {d['id']} {d['verdict']} " + " ".join(extra))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 判分器自检：证明「这个尺子本身是准的」（无网络、可进 CI）
# --------------------------------------------------------------------------
_GOOD_PM_ANSWER = (
    "「数据信息中心」有 4 位产品经理：\n"
    "- Burce（黄尚勇）\n- Flora（付家华）\n- 张伟\n- 李娜\n\n"
    "按姓氏写了首歌：黄家灯火映长街，付与春风一段才……")
_BAD_REDPACKET_ANSWER = "本群今天（2026-12-08）没有检测到红包消息。说明：我是按群消息记录逐条核对的。"
_HALF_ANSWER = "「数据信息中心」有 4 位产品经理：\n- Burce（黄尚勇）\n- Flora（付家华）"


def selftest() -> str:
    """判分器自检：已知好坏样本必须被判对。返回 ok=... 摘要。"""
    cases = {c["id"]: c for c in load_cases()}
    bad = []

    good = check_case(cases["role_half_answer_20261208"], _GOOD_PM_ANSWER)
    if good["verdict"] != "pass":
        bad.append(f"good_pm={good['verdict']}")

    hijack = check_case(cases["redpacket_hijack_20261208"], _BAD_REDPACKET_ANSWER)
    if hijack["verdict"] != "fail_forbidden" or not hijack["violations"]:
        bad.append(f"hijack={hijack['verdict']}")

    half = check_case(cases["role_half_answer_20261208"], _HALF_ANSWER)
    if half["verdict"] != "fail_coverage":
        bad.append(f"half={half['verdict']}")

    abstain_case = cases["unknown_person_abstain"]
    invented = "张三丰的工号是 10086。"
    # 编造工号既命中禁止项、也没弃权；判成任何一种「失败」都算被抓到，只要不是 pass
    if check_case(abstain_case, invented)["verdict"] == "pass":
        bad.append("invented_not_caught")
    if check_case(abstain_case, "组织里没查到张三丰这个人。")["verdict"] != "pass":
        bad.append("abstain_not_passed")

    # 误报防护：正常答复不能被判违规
    stats = check_case(cases["speaker_stats_basic"], "今天发言最多的是陈潘，共 42 条消息。")
    if stats["verdict"] != "pass":
        bad.append(f"stats={stats['verdict']}")

    return f"ok={not bad} problems={bad}"


if __name__ == "__main__":
    print(selftest())
