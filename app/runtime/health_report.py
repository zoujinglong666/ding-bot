# -*- coding: utf-8 -*-
"""主动决策健康度报告入口。

用法：
  python -m app.runtime.health_report            # 近 24 小时
  python -m app.runtime.health_report 72         # 近 72 小时
  python -m app.runtime.health_report 24 --json  # 输出结构化 JSON（便于二次分析）
"""
import json
import sys

from app.agent_core import health_report


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    hours = float(args[0]) if args else 24.0
    if "--json" in sys.argv:
        print(json.dumps(health_report.collect(hours), ensure_ascii=False, indent=2))
        return
    print(health_report.build_report(hours))


if __name__ == "__main__":
    main()
