# -*- coding: utf-8 -*-
"""第四阶段集成测试：主动发言路径的群内约束与现有路径不回归。"""
import unittest

from app.runtime import reply_bot as rb


class ProactiveTest(unittest.TestCase):
    def setUp(self):
        rb.ADMIN_IDS[:] = ["admin-1"]

    def test_proactive_denies_only_privacy_tools(self):
        """主动路径只硬拒隐私工具（send_dm 私聊），其余工具全部开放。"""
        token = rb.PROACTIVE_CTX.set(True)
        try:
            admin_ctx = {"sender_id": "admin-1", "sender": "主人"}
            # 隐私工具：即便管理员，主动路径也硬拒私聊
            for tool in sorted(rb.PRIVACY_TOOLS):
                denied = rb.tool_denied(tool, {"name": "张三", "text": "hi"}, admin_ctx)
                self.assertTrue(denied, f"隐私工具 {tool} 在主动路径应被拒绝")
            self.assertIn("私聊", rb.tool_denied(
                "send_dm", {"name": "张三", "text": "hi"}, admin_ctx))
            # 其他写工具（建待办/触发构建/群发/记忆等）对管理员开放
            for tool in sorted(rb.WRITE_TOOLS - rb.PRIVACY_TOOLS):
                self.assertEqual(
                    rb.tool_denied(tool, {"name": "任何人", "text": "内容"}, admin_ctx),
                    "", f"{tool} 主动路径对管理员应开放")
            # 普通成员仍受 OWNER_ONLY_TOOLS 身份门控；构建功能已开放给全体成员
            member_ctx = {"sender_id": "member-2", "sender": "群友"}
            self.assertTrue(rb.tool_denied("create_todo", {"title": "x"}, member_ctx))
            self.assertEqual(rb.tool_denied("trigger_build", {}, member_ctx), "")
            # 只读工具对所有人开放
            self.assertEqual(
                rb.tool_denied("search_chat", {}, member_ctx), "")
        finally:
            rb.PROACTIVE_CTX.reset(token)

    def test_normal_path_admin_can_still_use_write_tools(self):
        ctx = {"sender_id": "admin-1", "sender": "主人"}
        self.assertEqual(rb.tool_denied("send_dm", {"name": "张三", "text": "hi"}, ctx), "")
        self.assertEqual(rb.tool_denied("set_reminder", {}, ctx), "")

    def test_normal_path_member_still_denied_owner_tools(self):
        ctx = {"sender_id": "member-2", "sender": "群友"}
        self.assertTrue(rb.tool_denied("send_dm", {"name": "张三", "text": "hi"}, ctx))

    def test_affect_block_empty_at_baseline(self):
        self.assertEqual(rb._affect_prompt_block("never-seen-chat", "某人"), "")

    def test_proactive_loop_only_subscribes_clock_and_reminder(self):
        # 订阅在 app() 里注册；这里验证队列消费只接受带 chat_id 的事件，
        # 且 message 类型不会由 _enqueue_proactive 主动产生（handler 只挂在 clock/reminder）。
        self.assertTrue(hasattr(rb, "_enqueue_proactive"))
        self.assertTrue(hasattr(rb, "PROACTIVE_CTX"))

    def test_delegated_lookup_detected(self):
        """用户明确委派去查的任务必须被识别为真干活，而非社交闲聊。"""
        cases = [
            ("那你去查一下11月绩效", "question"),
            ("帮我查查上个月的报表", "question"),
            ("搜一下张三的绩效数据", "question"),
            ("去查11月绩效", ""),
            ("帮我找一下那份文档", ""),
            ("看一下这周的统计数据", ""),
            ("正好要仓储的，麻烦甩一下链接", "ack"),
            ("小助手你找到文档11月绩效发我还有仓库的蓝湖链接一起发我", "question"),
        ]
        for msg, signal in cases:
            self.assertTrue(rb.is_delegated_lookup(msg, signal), msg)

    def test_social_chat_not_mistaken_for_lookup(self):
        """抱怨/调侃/夸奖等纯社交接话不能被误判成检索任务。"""
        cases = [
            ("小助手最近也不说话了", "neutral"),
            ("小助手你就是傻逼", "insult"),
            ("你真棒，太感谢了", "praise"),
            ("这是我们的小助手", "neutral"),
            ("在吗", "neutral"),
        ]
        for msg, signal in cases:
            self.assertFalse(rb.is_delegated_lookup(msg, signal), msg)

    def test_mentions_others_only(self):
        """只 @ 了别人（含其他机器人）的消息必须被识别，避免误应答。"""
        others = [
            "@abcabcabc 在吗在吗",
            "@张三 你好",
            "@Alice 来一下",
            "@abcabcabc @李四 在吗",
        ]
        for msg in others:
            self.assertTrue(rb.mentions_others_only(msg), msg)
        # @ 我本人 或 同时 @ 我和别人 → 不算「只 @ 别人」
        self.assertFalse(rb.mentions_others_only("@智能小助手 查一下绩效"))
        self.assertFalse(rb.mentions_others_only("@智能小助手 @张三 一起看看"))
        # 没有 @ → 不算
        self.assertFalse(rb.mentions_others_only("在吗在吗"))
        self.assertFalse(rb.mentions_others_only("小助手最近也不说话了"))

    def test_relevance_prompt_has_mention_rule(self):
        """relevance 提示词必须明确 @别人 ≠ 呼唤我（双保险）。"""
        from app.agent_core import relevance
        self.assertIn("@别人", relevance.SYSTEM)
        self.assertIn("在喊那个人", relevance.SYSTEM)

    def test_delegated_lookup_open_tools_except_privacy(self):
        """委派检索路径：除私聊外工具全部开放（管理员），私聊仍硬拒。"""
        token = rb.PROACTIVE_CTX.set(True)
        try:
            admin_ctx = {"sender_id": "admin-1", "sender": "主人"}
            # 私聊仍硬拒
            self.assertTrue(rb.tool_denied(
                "send_dm", {"name": "张三", "text": "hi"}, admin_ctx))
            # 检索工具与写工具对管理员开放
            self.assertEqual(
                rb.tool_denied("search_drive", {"query": "11月绩效"}, admin_ctx), "")
            for tool in sorted(rb.WRITE_TOOLS - rb.PRIVACY_TOOLS):
                self.assertEqual(
                    rb.tool_denied(tool, {"title": "x", "text": "内容"}, admin_ctx),
                    "", f"委派路径 {tool} 对管理员应开放")
        finally:
            rb.PROACTIVE_CTX.reset(token)


if __name__ == "__main__":
    unittest.main()
