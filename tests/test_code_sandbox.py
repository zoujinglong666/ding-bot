# -*- coding: utf-8 -*-
"""受限计算沙箱的通用 Python 能力（random/f-string/global/类）与安全边界。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_core import code_sandbox  # noqa: E402


class CodeSandboxFeaturesTest(unittest.TestCase):
    def test_random_and_fstring_work(self) -> None:
        out = code_sandbox.run(
            "import random\n"
            "random.seed(7)\n"
            "x = sorted(random.sample(range(1, 36), 5))\n"
            "print(f'抽到={x}')"
        )
        self.assertIn("抽到=[", out)
        self.assertEqual(len(out.split("=", 1)[1].strip("[]").split(",")), 5)

    def test_global_class_and_common_pure_modules_work(self) -> None:
        out = code_sandbox.run(
            "import json, re, hashlib\n"
            "class Acc:\n"
            "    def __init__(self, v):\n"
            "        self.v = v\n"
            "    def add(self, n):\n"
            "        self.v += n\n"
            "        return self.v\n"
            "state = 0\n"
            "def tick():\n"
            "    global state\n"
            "    state += 1\n"
            "    return state\n"
            "a = Acc(1)\n"
            "data = json.loads('[1,2,3]')\n"
            "digits = len(re.findall('[0-9]', json.dumps(data)))\n"
            "print(f'{a.add(len(data))}:{tick()}:{digits}:"
            "{hashlib.sha256(b\"x\").hexdigest()[:4]}')"
        )
        parts = out.split(":")
        self.assertEqual(parts[0], "4")
        self.assertEqual(parts[1], "1")
        self.assertEqual(parts[2], "3")
        self.assertEqual(len(parts[3]), 4)

    def test_security_boundaries_remain(self) -> None:
        with self.assertRaises(code_sandbox.CalculationError):
            code_sandbox.run("import os\nprint(os.getcwd())")
        with self.assertRaises(code_sandbox.CalculationError):
            code_sandbox.run("print((1).__class__)")
        with self.assertRaises(code_sandbox.CalculationError):
            code_sandbox.run("print('{0.__class__}'.format(1))")
        with self.assertRaises(code_sandbox.CalculationError):
            code_sandbox.run("import subprocess")

    def test_error_lists_allowed_modules_from_single_source(self) -> None:
        with self.assertRaises(code_sandbox.CalculationError) as ctx:
            code_sandbox.run("import os")
        msg = str(ctx.exception)
        self.assertIn("random", msg)
        self.assertIn("unicodedata", msg)
        self.assertIn(code_sandbox.ALLOWED_MODULES_TEXT, msg)


if __name__ == "__main__":
    unittest.main()
