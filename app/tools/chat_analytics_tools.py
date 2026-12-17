# -*- coding: utf-8 -*-
"""群聊统计类确定性回答：不依赖模型概括，明确标注抽样范围。"""
from __future__ import annotations

import re
from collections import Counter

from app.agent_core.semantic_labels import SemanticPattern
from app.agent_core.tool_result import ToolResult

_NAME_STOPWORDS = {
    "花名", "昵称", "名字", "叫什么", "什么", "查询", "查一下", "查下", "群消息",
    "记录", "消息", "的", "了", "是", "谁", "最近", "近期", "近", "天", "一下",
    "帮我", "请问", "有没有", "是否", "关于", "相关", "性格", "画像", "分析",
    "总结", "评价", "成员", "群友", "大家", "所有人", "每个人", "群聊", "聊天",
    "聊天记录", "30天", "近30天", "最近30天", "全部", "所有", "发言", "记录里",
    "部门", "公司", "团队", "我们", "哪", "这个", "那个", "主管", "老板", "领导",
    "上级", "负责人", "同事", "高管", "高层", "管理层", "领导班子",
}
_BAD_NAME_CHARS = set("是不的了吗呢吧啊谁哪什怎为这那我你他她它咱")


def _plausible_name(name: str) -> bool:
    name = (name or "").strip()
    if not name or len(name) > 20:
        return False
    if any(ch in _BAD_NAME_CHARS for ch in name):
        return False
    return name not in _NAME_STOPWORDS and name not in {"我", "你", "他", "她", "TA", "ta", "谁"}


QUESTION_RE = SemanticPattern("mention_question", ("yes",), min_score=0.55)
CORRECTION_RE = SemanticPattern("chat_correction", ("yes",), min_score=0.55)

_LINE_RE = re.compile(r"原文：(.+)$")


def _member_names(roster_text: str) -> set[str]:
    """从群成员工具结果里抽出真名、花名和机器人名。"""
    names: set[str] = set()
    text = str(roster_text or "")
    for match in re.finditer(
            r"([A-Za-z][A-Za-z0-9_.-]{1,20})[（(]([\u4e00-\u9fa5]{2,4})[）)]", text):
        names.add(match.group(1))
        names.add(match.group(2))
    for match in re.finditer(r"([\u4e00-\u9fa5]{2,4})（(?:群主|普通成员|管理员)）", text):
        names.add(match.group(1))
    owner = re.search(r"群主\s*([\u4e00-\u9fa5]{2,4})", text)
    if owner:
        names.add(owner.group(1))
    bots = re.search(r"机器人：(.+)", text)
    if bots:
        for part in re.split(r"[、,，]", bots.group(1)):
            name = part.strip()
            if name:
                names.add(name)
    return names


def _mentioned_names(text: str) -> list[str]:
    """只取有明确称呼线索的名字，避免把普通词当人名统计。"""
    found: list[str] = []
    for match in re.finditer(r"@([\u4e00-\u9fa5]{2,4}|[A-Za-z][A-Za-z0-9_.-]{1,20})", text):
        found.append(match.group(1))
    for match in re.finditer(r"([\u4e00-\u9fa5]{2,4})(?:先生|同学|老师|总|经理)", text):
        found.append(match.group(1))
    return found


def extract_correction_hint(question: str, slots: dict | None = None) -> str:
    """纠错里补正的人名只读结构化槽位，不从原文猜名字。

    之前用「X不是吗/先生/同学/老师/总/吧/呢」猜谁被纠正，既猜不准，
    还可能把普通词当人名写进统计结论。结构化信号缺失时返回空，
    排名完全以真实消息证据为准。
    """
    data = slots if isinstance(slots, dict) else {}
    for key in ("target_ref", "target_name", "target", "person"):
        value = str(data.get(key) or "").strip()
        if 2 <= len(value) <= 20:
            return value
    return ""


def render_outsider_ranking(roster_text: str, chat_text: str,
                            hint_name: str = "", days: int = 30,
                            chat_result: ToolResult | None = None) -> str | None:
    """按工具原文统计群外被提及人；样本范围必须如实写出。"""
    result = chat_result or ToolResult.from_legacy("search_chat", str(chat_text or ""))
    members = _member_names(roster_text)
    counts: Counter[str] = Counter()
    for line in str(chat_text or "").splitlines():
        match = _LINE_RE.search(line)
        if not match:
            continue
        for name in _mentioned_names(match.group(1)):
            if name in members or name in _NAME_STOPWORDS:
                continue
            if not _plausible_name(name):
                continue
            counts[name] += 1
    scope = result.scope_text(days)
    if result.truncated:
        scope += "样本"
    ranked = counts.most_common(5)
    if not ranked and not hint_name:
        return (f"我在{scope}里没有识别到可确认的群外人名。"
                "这只是抽样结果，不等于全群没有人被提及。")
    lines = [f"- {name}：{count} 次（样本内）" for name, count in ranked]
    if hint_name and hint_name not in members and hint_name not in counts:
        lines.append(f"- {hint_name}：样本里未再次命中，但不在群成员名单中，属于群外人。")
    return (f"按{scope}统计，被提及的非群成员：\n" + "\n".join(lines)
            + "\n\n注意：这是工具返回的抽样，不是全量消息统计。")
