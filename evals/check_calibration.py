# -*- coding: utf-8 -*-
"""CI 对账：置信度分桶表必须由标注集生成，不能手改后忘同步。"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from evals.calibrate_confidence import OUT, build_all  # noqa: E402

TOL = 0.011


def check() -> list[str]:
    expected = build_all()
    try:
        got = json.loads(OUT.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"校准表 {OUT.name} 不存在或无法解析：{e}"]
    problems: list[str] = []
    for scale in ("rule", "vector"):
        want, have = expected.get(scale) or [], got.get(scale) or []
        if len(want) != len(have):
            problems.append(f"{scale} 分桶数量 {len(have)} != 实测 {len(want)}")
            continue
        for i, (a, b) in enumerate(zip(want, have, strict=True)):
            for key in ("lo", "hi", "accuracy", "n"):
                if abs(float(a[key]) - float(b[key])) > TOL:
                    problems.append(
                        f"{scale}[{i}].{key}={b[key]} 与实测 {a[key]} 不符（请重跑 "
                        "evals/calibrate_confidence.py --write）")
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("[CALIB] 未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("[CALIB] 通过：rule/vector 分桶表与标注集一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
