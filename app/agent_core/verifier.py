# -*- coding: utf-8 -*-
"""通用证据校验器：回答里的编号/提交/证据引用必须来自工具结果。

这是事实门禁的通用层；人员字段仍由 tool_evidence.verify_grounding 负责。
"""
from __future__ import annotations

import re

_BUILD_RE = re.compile(r"#(\d{2,})")
_COMMIT_RE = re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b")
_EVIDENCE_RE = re.compile(r"\b(E\d+)\b")
# 链接/图片地址里的十六进制串是资源 ID / 签名，不是提交号，不能参与编号核验或脱敏。
# 2026-12-29 tbad2a689：图片 URL 和蓝湖 URL 的 ID 被误判为提交号并替换成
# 「（提交号未核验）」，直接把可点击链接改坏。
_URL_RE = re.compile(r"https?://[^\s<>\"'）】]+", re.I)
_REDACT_NOTE = "\n\n（部分编号未在工具结果中核验，已隐去。）"


_URL_TRAILING = ").,;，。；）】>\"'"


def extract_urls(text: str) -> list[str]:
    """从文本中提取 http(s) 链接，去掉 Markdown/句末标点；唯一 URL 解析口径。"""
    out: list[str] = []
    for match in _URL_RE.finditer(str(text or "")):
        url = match.group(0).rstrip(_URL_TRAILING)
        if url and url not in out:
            out.append(url)
    return out


def _mask_urls(text: str) -> str:
    return _URL_RE.sub(lambda m: " " * len(m.group(0)), str(text or ""))


def _sub_outside_urls(text: str, pattern: re.Pattern, repl) -> str:
    """只在 URL 之外的正文里做正则替换，保留链接原样。"""
    source = str(text or "")
    out: list[str] = []
    pos = 0
    for match in _URL_RE.finditer(source):
        out.append(pattern.sub(repl, source[pos:match.start()]))
        out.append(match.group(0))
        pos = match.end()
    out.append(pattern.sub(repl, source[pos:]))
    return "".join(out)


def _evidence_text(observations: list[dict]) -> str:
    parts: list[str] = []
    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        parts.append(str(obs.get("result") or ""))
        if obs.get("evidence_id"):
            parts.append(str(obs["evidence_id"]))
    return "\n".join(parts)


def verify_answer_evidence(answer: str, observations: list[dict]) -> list[str]:
    """返回无证据支持的断言列表；空列表表示通过。"""
    text = _mask_urls(answer)
    evidence = _evidence_text(observations)
    violations: list[str] = []
    for number in sorted(set(_BUILD_RE.findall(text))):
        if number not in evidence:
            violations.append(f"构建号 #{number} 无证据")
    for commit in sorted(set(_COMMIT_RE.findall(text))):
        if commit not in evidence:
            violations.append(f"提交 {commit} 无证据")
    for eid in sorted(set(_EVIDENCE_RE.findall(text))):
        if eid not in evidence:
            violations.append(f"证据 {eid} 无证据")
    return violations


def redact_unsupported(answer: str, violations: list[str]) -> str:
    """隐去无证据编号，并附短提示；链接里的 ID 保持原样不替换。"""
    result = str(answer or "")
    for violation in violations:
        number = re.search(r"#(\d+)", violation)
        if number and "构建号" in violation:
            result = _sub_outside_urls(
                result, re.compile(rf"#{re.escape(number.group(1))}"), "#（未核验）")
            continue
        commit = re.search(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b", violation)
        if commit and "提交" in violation:
            result = _sub_outside_urls(
                result, re.compile(rf"\b{re.escape(commit.group(0))}\b"),
                "（提交号未核验）")
            continue
        eid = re.search(r"\b(E\d+)\b", violation)
        if eid and "证据" in violation:
            result = _sub_outside_urls(
                result, re.compile(rf"\b{re.escape(eid.group(0))}\b"),
                "（证据未核验）")
    if _REDACT_NOTE not in result:
        result += _REDACT_NOTE
    return result
