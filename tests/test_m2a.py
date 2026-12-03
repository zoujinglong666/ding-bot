# -*- coding: utf-8 -*-
"""M2a 单元测试：输入清洗 clean_text / 问题提取 extract_question / 路由快筛 fast_path_ok"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

from reply_bot import clean_text, extract_question, fast_path_ok, detect_expert


def test_clean():
    # CLI 提示剥离（实测中提示总在消息尾部，剥至行尾）
    assert clean_text("你好 注意：如需下载使用 dws chat message download-media") == "你好"
    assert clean_text("[图片消息](mediaId=@x) 注意：如需下载使用dws chat message download-media") == "[媒体]"
    # 媒体占位符归一（带链接/不带链接两种形态）
    assert "[媒体]" in clean_text("[图片消息](mediaId=@lQLPJxx)看看这个")
    assert "[媒体]" in clean_text("[图片消息]看看这个")
    # 控制字符过滤
    assert clean_text("a\x00b\x07c") == "abc"
    # 空白归一
    assert clean_text("你好\u3000\u3000  世界") == "你好 世界"
    assert clean_text("a\n\n\n\nb") == "a\n\nb"
    # 超长截断
    long = clean_text("测" * 3000)
    assert len(long) < 3000 and long.endswith("…（超长已截断）")
    print("clean_text ✅")


def test_extract():
    M = "@智能小助手"
    # 正常提问
    assert extract_question(f"{M}  今天有什么新闻") == "今天有什么新闻"
    # @ 后只有图片 → 空串（引导话术）
    assert extract_question(f"{M} [图片消息](mediaId=@x)") == ""
    # 无 @ → None
    assert extract_question("普通聊天") is None
    assert extract_question("") is None
    # CLI 提示混入也被清洗（尾部）
    q = extract_question(f"{M} 查下排期 注意：如需下载使用 dws chat message download-media")
    assert q == "查下排期"
    print("extract_question ✅")


def test_fast_path():
    import reply_bot
    old_proxy = reply_bot.PROXY_CHAT
    reply_bot.PROXY_CHAT = False  # 本用例验证「仅 @ 触发」的基础行为，与代聊模式无关
    try:
        base = {
            "event_id": "e1",
            "sender": "张三",
            "sender_open_dingtalk_id": "uid1",
            "conversation_id": "cid1",
            "type": "user_im_message_receive_group_all",
        }
        seen_clear()
        ok, q = fast_path_ok({**base, "content": "@智能小助手 你好"})
        assert ok and q == "你好"
        # 重复 event_id → 拦截
        ok2, _ = fast_path_ok({**base, "content": "@智能小助手 再来"})
        assert not ok2
        # 机器人 sender → 拦截
        seen_clear()
        ok3, _ = fast_path_ok({**base, "event_id": "e2", "sender": "智能小助手", "content": "x"})
        assert not ok3
        # 黑名单机器人 → 拦截
        ok4, _ = fast_path_ok({**base, "event_id": "e3", "sender": "biubiubiu", "content": "@智能小助手 hi"})
        assert not ok4
        # 无触发词 → 拦截
        ok5, _ = fast_path_ok({**base, "event_id": "e4", "content": "普通消息"})
        assert not ok5
    finally:
        reply_bot.PROXY_CHAT = old_proxy
    print("fast_path_ok ✅")


def seen_clear():
    from reply_bot import seen_events
    seen_events.clear()


def test_expert():
    e = detect_expert("@智能小助手 年假有几天怎么请")
    assert e and e["key"] == "hr" and e["header"].startswith("🧑‍💼")
    assert detect_expert("发票丢了怎么报销")["key"] == "finance"
    assert detect_expert("这个合同有违约条款风险吗")["key"] == "legal"
    assert detect_expert("接口报错500怎么排查")["key"] == "tech"
    assert detect_expert("今天天气不错") is None
    print("detect_expert ✅")


def test_quoted_message():
    seen_clear()
    evt = {
        "event_id": "q-1",
        "sender": "邹京龙",
        "sender_open_dingtalk_id": "uid1",
        "conversation_id": "cid1",
        "type": "user_im_message_receive_group_all",
        "content": "@智能小助手 这些功能你有吗",
        "quoted_message": {"sender": "Felix",
                           "content": "群聊机器人\n群聊自动回复\n私聊自动回复\n撤回监听"},
    }
    ok, q = fast_path_ok(evt)
    assert ok and "群聊自动回复" in q and "这些功能你有吗" in q, q
    assert "Felix" in q
    print("quoted_message 上下文 ✅")


if __name__ == "__main__":
    test_clean()
    test_extract()
    test_fast_path()
    test_expert()
    test_quoted_message()
    print("M2a 单元测试全部通过 ✅")
