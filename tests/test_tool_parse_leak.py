# -*- coding: utf-8 -*-
"""离线验证：标记泄漏文本能否被新解析器正确提取（不实际执行工具）"""
import json
import re

text = (
    "好的邹京龙，正在为你创建临时定时提醒，每分钟提醒一次「喝水啦」，共发 5 次，发满后自动关闭～\n\n"
    '[TOOL] set_reminder {"text": "喝水啦 💧 记得起身活动一下", "interval_minutes": 1, "times": 5}'
)
m = re.search(r"\[TOOL\]\s*(\w+)\s*(\{.*)?", text)
arg = m.group(2).strip()
s, e = arg.find("{"), arg.rfind("}")
args = json.loads(arg[s:e + 1])
print("tool:", m.group(1), "| args:", args)
assert m.group(1) == "set_reminder" and args["times"] == 5 and args["interval_minutes"] == 1
print("解析 ✅ 该泄漏文本现在会被正确执行")
