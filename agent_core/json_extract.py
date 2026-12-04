# -*- coding: utf-8 -*-
"""模型 JSON 输出的健壮提取。

背景：模型很常在 JSON 前后带额外文字（如「好的，判断如下：\\n```json\\n{...}\\n```」）。
此前各层解析口径不一：
  - agent_intent._parse_json_obj 用 find("{")/rfind("}") —— 能容忍前后文字
  - speak_gate._parse_verdict / relevance.parse 只在 startswith("```") 时剥 fence
    —— 模型一旦先说一句话就整体解析失败，实测占主动决策失败的多数。
统一到这里的 extract_json_obj，让各层口径一致、失败率可控。
"""
from __future__ import annotations

import json
from typing import Any


def extract_json_obj(text: Any) -> dict | None:
    """从模型输出里提取第一个完整 JSON 对象；失败返回 None（调用方决定如何降级）。

    容忍：markdown code fence、前后解释文字、尾部多余内容。
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    # 剥掉 markdown fence（无论是否在开头）
    if "```" in raw:
        raw = raw.replace("```json", "```").replace("```JSON", "```")
        parts = raw.split("```")
        # 取第一个含 { 的片段（fence 内通常是纯 JSON）
        for part in parts:
            if "{" in part and "}" in part:
                raw = part.strip()
                break
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    candidate = raw[start:end + 1]
    try:
        obj = json.loads(candidate)
    except (ValueError, TypeError):
        # 二次尝试：有些模型会输出尾随逗号
        try:
            obj = json.loads(candidate.replace(",}", "}").replace(",]", "]"))
        except (ValueError, TypeError):
            return None
    return obj if isinstance(obj, dict) else None
