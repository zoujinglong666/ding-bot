# -*- coding: utf-8 -*-
"""`python -X utf8 -m app.agent_core.replay <子命令>` 的入口。"""
from __future__ import annotations

import sys

from app.agent_core.replay.cli import main

if __name__ == "__main__":
    sys.exit(main())
