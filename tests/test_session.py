# -*- coding: utf-8 -*-
"""统一会话状态测试：多轮延续、开放问题、过期、渲染。"""
import time
import unittest

from app.agent_core import session as sm


class SessionStateTest(unittest.TestCase):
    def setUp(self):
        sm.reset()

    def tearDown(self):
        sm.reset()

    def test_record_and_render_turns(self):
        sm.record_turn("c1", "张三", sm.USER, "张三", "你帮我查绩效")
        sm.record_turn("c1", "张三", sm.BOT, "智能小助手", "要哪个产品的？")
        ctx = sm.render_context("c1", "张三")
        self.assertIn("张三", ctx)
        self.assertIn("要哪个产品的", ctx)

    def test_open_question_set_and_cleared_by_user(self):
        """机器人问的问题，用户一开口就算已作答。"""
        sm.set_open_question("c1", "张三", "要哪个产品的？")
        self.assertIn("要哪个产品的", sm.render_context("c1", "张三"))
        sm.record_turn("c1", "张三", sm.USER, "张三", "正好要仓储的")
        ctx = sm.render_context("c1", "张三")
        self.assertNotIn("还没回答", ctx)

    def test_pending_task_rendered(self):
        sm.set_pending_task("c1", "张三", "查11月绩效文档")
        self.assertIn("查11月绩效文档", sm.render_context("c1", "张三"))

    def test_expired_session_renders_empty(self):
        old = time.time() - 10000
        sm.record_turn("c1", "张三", sm.USER, "张三", "很久以前的话", now=old)
        sm.set_open_question("c1", "张三", "老问题", now=old)
        self.assertEqual(sm.render_context("c1", "张三"), "")

    def test_session_isolated_per_actor(self):
        sm.record_turn("c1", "张三", sm.USER, "张三", "张三的话")
        sm.record_turn("c1", "李四", sm.USER, "李四", "李四的话")
        self.assertIn("张三的话", sm.render_context("c1", "张三"))
        self.assertNotIn("张三的话", sm.render_context("c1", "李四"))

    def test_turns_capped(self):
        for i in range(30):
            sm.record_turn("c1", "张三", sm.USER, "张三", f"消息{i}")
        ctx = sm.render_context("c1", "张三", limit=100)
        # 最多保留 MAX_TURNS 轮，早期消息被挤出
        self.assertNotIn("消息0\n", ctx + "\n")

    def test_bot_turn_visible_to_next_round(self):
        """机器人主动说的话必须能被下一轮看到（此前主动路径失忆的根因）。"""
        sm.record_turn("c1", "张三", sm.BOT, "智能小助手", "要哪个产品的？")
        ctx = sm.render_context("c1", "张三")
        self.assertIn("我(机器人)", ctx)
        self.assertIn("要哪个产品的", ctx)


if __name__ == "__main__":
    unittest.main()
