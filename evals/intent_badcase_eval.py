# -*- coding: utf-8 -*-
"""意图契约 badcase 离线评测：不调用模型，直接校验 mode/missingSlots/gate。"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core.intent_contract import (  # noqa: E402
    INTENT_CONTRACT_VERSION, INTENT_DEFINITIONS, apply_intent_contract, decide_gate,
)

CASES = Path(__file__).resolve().parent / "intent_badcases.json"


def main() -> int:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    total = 0
    failed = 0
    by_intent: dict[str, Counter] = defaultdict(Counter)
    for idx, case in enumerate(cases, 1):
        result = apply_intent_contract(case["result"], case["question"])
        gate = decide_gate(result)
        intent = str(case["result"].get("intent") or "")
        expect = case["expect"]
        ok = result["mode"] == expect["mode"] and gate == expect["gate"]
        by_intent[intent]["total"] += 1
        if not ok:
            failed += 1
            by_intent[intent]["failed"] += 1
            print(f"[FAIL] {idx}. {case['question']} "
                  f"mode={result['mode']}/{expect['mode']} "
                  f"gate={gate}/{expect['gate']} missing={result['missingSlots']}")
        total += 1
    for intent, counts in sorted(by_intent.items()):
        print(f"[INTENT] {intent}: {counts['total'] - counts['failed']}/{counts['total']}")
    for intent, definition in sorted(INTENT_DEFINITIONS.items()):
        assert definition["positive_examples"] and definition["negative_examples"], intent
    print(f"[SUMMARY] contract={INTENT_CONTRACT_VERSION} total={total} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
