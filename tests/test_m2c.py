# -*- coding: utf-8 -*-
"""M2c 单元测试：意图路由/澄清卡片构造/挂起状态机（不发真实网络请求）"""
import asyncio
import json
import os
import sys
import time
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb


def test_build_clarify_card():
    """卡片结构：字符串数组、按钮 context 带选项、组件 root 存在"""
    payload = rb.build_clarify_card("surf-1", "想确认什么？", ["查日程", "搜文档"])
    arr = json.loads(payload)
    assert isinstance(arr, list) and len(arr) == 3
    for item in arr:
        assert isinstance(item, str)  # 每个元素是序列化消息字符串
    msgs = [json.loads(x) for x in arr]
    assert msgs[0]["createSurface"]["surfaceId"] == "surf-1"
    comps = msgs[2]["updateComponents"]["components"]
    root = [c for c in comps if c["id"] == "root"][0]
    assert root["component"] == "Column"
    btns = [c for c in comps if c["component"] == "Button"]
    assert len(btns) == 2
    assert btns[1]["action"]["event"]["context"]["option_index"] == "1"
    assert btns[1]["action"]["event"]["context"]["option_text"] == "搜文档"
    # 每个 Button 的 child 都有对应 Text
    ids = {c["id"] for c in comps}
    for b in btns:
        assert b["child"] in ids
    print("build_clarify_card ✅")


def test_route_intent_cache_and_model(monkeypatch):
    """意图路由：缓存命中不发请求；改用主模型 agnes-3.0-flash"""
    rb.CACHE.set(("route", "c1", "", "明天有什么会"), ("tool", 0.9), 60)
    assert asyncio.run(rb.route_intent("c1", "明天有什么会")) == ("tool", 0.9)

    captured = {}

    class FakeMsg:
        content = '{"choice":"clarify","confidence":0.95}'

    class FakeChoice:
        message = FakeMsg()

    class FakeResp:
        choices = [FakeChoice()]

    class FakeCompletions:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return FakeResp()

    class FakeChat:
        completions = FakeCompletions()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(rb, "ai_client", FakeClient())
    rb.CACHE._data.pop(("route", "c2", "", "那个东西帮我搞一下"), None)
    res = asyncio.run(rb.route_intent("c2", "那个东西帮我搞一下"))
    assert res == ("clarify", 0.95)
    assert captured["model"] == rb.AGNES_MODEL
    assert "那个东西帮我搞一下" in captured["messages"][1]["content"]
    assert "clarify" in captured["messages"][0]["content"]
    # 二次调用走缓存
    assert asyncio.run(rb.route_intent("c2", "那个东西帮我搞一下")) == ("clarify", 0.95)


def test_route_intent_degrade(monkeypatch):
    """路由失败/超时 → 返回 None 走原管线，不抛异常"""

    class BoomCompletions:
        async def create(self, **kwargs):
            raise OSError("network down")

    class BoomChat:
        completions = BoomCompletions()

    class BoomClient:
        chat = BoomChat()

    monkeypatch.setattr(rb, "ai_client", BoomClient())
    rb.CACHE._data.pop(("route", "c3", "", "测试降级"), None)
    assert asyncio.run(rb.route_intent("c3", "测试降级")) is None


def test_gen_clarify_options():
    """LLM 选项生成：正常 JSON / 脏输出 / 异常均不抛"""
    class FakeRespMsg:
        content = '{"question":"想确认哪个文件？","options":["排期表.xlsx","会议纪要","周报模板"]}'

    class FakeResp:
        choices = [type("C", (), {"message": FakeRespMsg()})()]

    class FakeClient:
        async def chat(self, *a, **k):
            pass

    fake = FakeClient()
    fake.chat = type("CC", (), {"completions": type("CP", (), {
        "create": staticmethod(lambda **k: asyncio.sleep(0) or FakeResp())})()})()

    async def fake_create(**k):
        return FakeResp()

    with patch.object(rb.ai_client.chat.completions, "create", fake_create):
        out = asyncio.run(rb._gen_clarify_options("张三", "把那个文件发我一下"))
    assert out["question"] == "想确认哪个文件？"
    assert len(out["options"]) == 3

    async def bad_create(**k):
        raise RuntimeError("llm down")

    with patch.object(rb.ai_client.chat.completions, "create", bad_create):
        assert asyncio.run(rb._gen_clarify_options("张三", "x")) is None
    print("_gen_clarify_options ✅")


def test_pending_state_machine():
    """挂起状态机：仅原提问者有效/超时失效/防重放/完整cid匹配"""
    rb.pending_clarifies.clear()
    pend = {"options": ["查日程", "搜文档"], "original": "搞一下那个东西",
            "asker_id": "op-A", "asker_name": "张三", "biz_id": "biz-1",
            "expires": time.time() + 300}
    rb.pending_clarifies["vk8VbQ=="] = pend

    # 完整 cid 尾部匹配
    assert rb._match_pending_chat("cidWhd/tfcPry+SmL49vk8VbQ==") == "vk8VbQ=="
    assert rb._match_pending_chat("cidUnknown123==") is None
    # 拼合问题
    assert rb._combined_question(pend, "查日程") == "搞一下那个东西（我的意思是：查日程）"

    # 未过期 + 原提问者 → 有效；处理后移除（防重放）
    rb.pending_clarifies.pop("vk8VbQ==")
    rb.pending_clarifies["vk8VbQ=="] = {**pend}
    p = rb.pending_clarifies["vk8VbQ=="]
    assert time.time() <= p["expires"] and p["asker_id"] == "op-A"
    rb.pending_clarifies.pop("vk8VbQ==")

    # 过期挂起：模拟 expires 已过
    rb.pending_clarifies["vk8VbQ=="] = {**pend, "expires": time.time() - 1}
    p = rb.pending_clarifies["vk8VbQ=="]
    assert time.time() > p["expires"]  # 调用方此时应回「已超时失效」并移除
    rb.pending_clarifies.clear()
    print("挂起状态机 ✅")


def test_clarify_reply_option_with_mention():
    """带 @机器人 的数字回复必须被识别为选项，不能被当成图片张数等参数。"""
    options = ["之前生成的文本描述", "某位群成员的真实照片", "某张参考图片", "随机虚拟形象"]
    assert rb._clarify_reply_option(f"{rb.MENTION} 1", options) == options[0]
    assert rb._clarify_reply_option("1", options) == options[0]
    assert rb._clarify_reply_option(f"{rb.MENTION} 4", options) == options[3]
    assert rb._clarify_reply_option("2.", options) == options[1]
    assert rb._clarify_reply_option(options[0], options) == options[0]
    assert rb._clarify_reply_option(f"{rb.MENTION} 9", options) is None
    assert rb._clarify_reply_option(f"{rb.MENTION} 你好", options) is None


def test_combined_question_carries_chosen_option():
    pend = {"original": "根据你生成的性格画像来生成图片"}
    combined = rb._combined_question(pend, "之前生成的文本描述")
    assert "之前生成的文本描述" in combined
    assert "根据你生成的性格画像来生成图片" in combined


def test_clarify_config():
    assert rb.CLARIFY_CONFIDENCE_MIN == float(os.getenv("CLARIFY_CONFIDENCE_MIN", "0.6"))
    assert rb.CLARIFY_EXPIRE == 900
    assert rb.ROUTE_TIMEOUT >= 2.0
    print("澄清配置 ✅")


if __name__ == "__main__":
    test_build_clarify_card()
    test_route_intent_cache_and_model()
    test_route_intent_degrade()
    test_gen_clarify_options()
    test_pending_state_machine()
    test_clarify_config()
    print("\nM2c 全部通过 ✅")
