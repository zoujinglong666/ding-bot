# -*- coding: utf-8 -*-
"""I1 单出口守卫：文本发送只能从 `app.agent_core.turn.compose_turn` 编排出去。

规则只有一条：**谁定义传输、谁才能调用它**。
- `message_delivery.send_reply` 是唯一传输实现，可以自己调用自己；
- `bot.py` 是独立的 Outgoing 回调服务，自带 aiohttp 版 `send_reply`，与群聊运行时无关；
- 其它任何模块（`reply_bot` / `pipeline_service` / 新写的 handler）都只能把
  `send_reply` 作为**可调用对象**注入 `compose_turn`，不得直接调用。

这样新增一个 handler 时，忘记走 compose 会立刻被这条用例拦下，而不是等线上出现
「两条回复」或「绕过异常说明」才发现（AGENTS.md I1 / §3.1）。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from single_exit_guard import violations

ROOT = Path(__file__).resolve().parent.parent


class SingleSendExitTest(unittest.TestCase):
    def test_no_direct_transport_calls_outside_owner(self):
        found = violations(ROOT)
        self.assertEqual(
            found, [],
            "文本发送必须经 compose_turn 单出口；以下位置仍在直调 send_reply:\n  "
            + "\n  ".join(found))

    def test_single_exit_is_compose_turn(self):
        from app.agent_core import turn

        self.assertTrue(callable(turn.compose_turn))
        self.assertTrue(callable(turn.say))

    def test_known_long_tail_paths_go_through_exit(self):
        """提醒 / 卡片回调 / 后台导出这些「回合外」文本也必须走 `_say`。"""
        source = (ROOT / "app/runtime/reply_bot.py").read_text(encoding="utf-8", errors="ignore")
        self.assertIn("async def _say(", source)
        self.assertIn("await _say(chat_id, f\"⏰ 定时提醒", source)
        self.assertIn("spawn(_say(", source)


if __name__ == "__main__":
    unittest.main()
