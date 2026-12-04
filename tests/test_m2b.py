# -*- coding: utf-8 -*-
"""M2b 单元测试：缓存体系 / 输出脱敏 / 工具注册表 / 参数校验 / QC 辅助（不发真实网络请求）"""
from unittest.mock import patch
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

import reply_bot
import chat_tools
import office_tools
import directory_tools
import product_links
from reply_bot import (
    CACHE,
    TOOL_GUARD_PREFIX,
    TOOL_REGISTRY,
    _find_lists,
    _pick,
    clean_text,
    mask_sensitive,
    run_tool,
)


def test_cache():
    c = CACHE
    c.hits = c.misses = 0
    c.set("k1", "v1", 60)
    assert c.get("k1") == "v1"
    c.set("k2", "v2", 0)  # 立即过期
    import time
    time.sleep(0.01)
    assert c.get("k2") is None
    assert c.misses >= 1
    # LRU 上限驱逐
    small = type(c)(maxsize=3)
    for i in range(5):
        small.set(f"x{i}", i, 60)
    assert small.get("x0") is None and small.get("x4") == 4  # x0 被挤出
    print("TTLLRUCache ✅")


def test_mask():
    assert mask_sensitive("联系13812345678") == "联系138****5678"
    m = mask_sensitive("邮箱 zhangsan@corp.example.com")
    assert "zhangsan" not in m and "@corp.example.com" in m
    assert mask_sensitive("身份证110101199001011234") == "身份证110101********1234"
    # 普通数字不受影响
    assert mask_sensitive("订单号 12345678901 共 3 件") == "订单号 12345678901 共 3 件"
    print("mask_sensitive ✅")


def test_pick_find():
    assert _pick({"a": "", "b": None, "c": 1}, "a", "b", "c") == 1
    assert _pick({"a": "x"}, "b") == ""
    data = {"data": {"files": [{"name": "a"}, {"name": "b"}], "count": 2}}
    assert _find_lists(data) == [[{"name": "a"}, {"name": "b"}]]
    assert _find_lists({"x": 1}) == []
    print("_pick/_find_lists ✅")


def test_registry():
    for name, spec in TOOL_REGISTRY.items():
        assert callable(spec["run"]) and spec["desc"] and isinstance(spec["params"], dict)
        for pname, rule in spec["params"].items():
            assert rule.get("type") in ("str", "int", "dict")
    # P1 只读为主：有意加入的写操作仅限管理员，其余不允许破坏性工具名
    forbidden = ("delete", "remove", "update", "create", "send")
    allowed_writes = {"send_dm", "create_calendar_event", "send_group_message",
                      "create_todo", "handle_approval", "submit_leave", "trigger_build",
                      "memory_save"}
    for name in TOOL_REGISTRY:
        if name in allowed_writes:
            continue
        assert not any(f in name for f in forbidden), f"注册表混入非只读工具: {name}"
    assert set(TOOL_REGISTRY) == {
        "search_drive", "read_doc", "search_chat", "search_contact", "user_detail",
        "search_calendar", "search_minutes", "read_minutes", "read_sheet",
        "set_reminder", "search_web", "send_dm",
        "create_calendar_event", "send_group_message", "read_message_thread", "create_todo",
        "list_group_members",
        "list_approvals", "approval_detail", "handle_approval", "submit_leave",
        "trigger_build", "memory_save", "memory_search", "jenkins_log",
        "gitlab_tree", "gitlab_read_file", "gitlab_search_code",
    }
    for name in allowed_writes:
        assert name in reply_bot.OWNER_ONLY_TOOLS, f"写操作 {name} 必须仅管理员可用"
    print("TOOL_REGISTRY ✅")


def test_search_web_registered_and_fallback():
    assert "search_web" in TOOL_REGISTRY
    assert TOOL_REGISTRY["search_web"]["params"]["query"]["required"] is True
    assert "search_web" in reply_bot._planner_catalog(True)  # 规划器可见
    if not reply_bot.TAVILY_API_KEY:
        obs = asyncio.run(run_tool("search_web", {"query": "深圳天气"}, {}))
        assert "联网搜索未配置" in obs, obs
    else:
        print("  （已配置 TAVILY_API_KEY，跳过离线兜底断言）")
    print("search_web 注册/兜底 ✅")


@patch.object(reply_bot, "ADMIN_IDS", ["test-admin"])
def test_run_tool_validation():
    ctx = {"sender_id": "test-admin"}
    assert "仅管理员" in asyncio.run(run_tool("read_doc", {}, {}))
    # 未知工具
    out = asyncio.run(run_tool("no_such", {}, {}))
    assert "未知工具" in out
    # 缺必填参数 → 回喂修正提示，不执行
    out = asyncio.run(run_tool("search_drive", {}, ctx))
    assert "参数校验失败" in out and "query" in out
    out = asyncio.run(run_tool("read_doc", {"node": " "}, ctx))
    assert "参数校验失败" in out
    # int 参数类型错误
    out = asyncio.run(run_tool("search_chat", {"days": "abc"}, {"chat_id": "c"}))
    assert "参数校验失败" in out and "days" in out
    # int 字符串可转换
    out = asyncio.run(run_tool("search_calendar", {"date": "not-a-date"}, ctx))
    assert "无效" in out  # 走到执行层才发现日期非法
    # 注入防护前缀只在实际执行成功的回喂里（校验失败不需前缀）
    assert not asyncio.run(run_tool("search_drive", {}, ctx)).startswith(TOOL_GUARD_PREFIX)
    print("run_tool 参数校验 ✅")


def test_clean_still_ok():
    assert clean_text("你好 注意：如需下载使用 dws chat message download-media") == "你好"
    assert "[媒体]" in clean_text("[图片消息](mediaId=@x)看看这个")
    print("clean_text 回归 ✅")


def test_chat_evidence_format():
    m = {"messageId": "mid1", "senderName": "赖福彬",
         "createTime": "2026-12-01 10:00:00", "text": "排期改成周五"}
    line = reply_bot._fmt_msg_line(m)
    assert "时间：2026-12-01 10:00:00" in line
    assert "发言人：赖福彬" in line and "原文：排期改成周五" in line
    assert "messageId：mid1" in line and "链接" not in line  # 无真实链接不编造
    m2 = dict(m, messageLink="https://example.com/m/1")
    assert "链接：https://example.com/m/1" in reply_bot._fmt_msg_line(m2)
    print("_fmt_msg_line 证据模板 ✅")


def test_chat_evidence_enforced():
    obs = [{"tool": "search_chat", "structured": True,
            "result": "- 时间：2026-12-01 10:00:00｜发言人：赖福彬｜"
                      "原文：排期改成周五｜messageId：mid1"}]
    # 默认简洁：答案给出结论就够了，不追加原文
    assert reply_bot._enforce_chat_evidence("大家定了周五排期", obs, "谁说过排期的事") == "大家定了周五排期"
    assert reply_bot._enforce_chat_evidence("总结一下群聊", obs, "总结一下群聊") == "总结一下群聊"
    assert reply_bot._enforce_chat_evidence("主人，谢谢确认。", obs, "你回答对了") == "主人，谢谢确认。"
    # 只有明确索要原文才附；已带 messageId 不重复追加
    out = reply_bot._enforce_chat_evidence("大家定了周五排期", obs, "把原文发出来")
    assert "【消息原文" in out and "mid1" in out
    same = "赖福彬（messageId: mid1）"
    assert reply_bot._enforce_chat_evidence(same, obs, "把原话贴出来") == same
    print("_enforce_chat_evidence ✅")


def test_chat_query_keyword():
    kw = reply_bot._chat_query_keyword("@智能小助手 谁说过排期？")
    assert "排期" in kw and "@" not in kw
    print("_chat_query_keyword ✅")


def test_asks_about_self_and_evidence():
    assert reply_bot._asks_about_self("昨天的体彩结果你预测对了吗")
    assert reply_bot._asks_about_self("你之前说过什么")
    assert not reply_bot._asks_about_self("谁说过体彩")
    obs = [{"tool": "search_chat", "structured": True,
            "result": "- 时间：2026-12-02 20:40:00｜发言人：智能小助手｜"
                      "原文：我预测主胜｜messageId：mid2"}]
    # 默认简洁：答案已给出预测内容就不再附原文
    assert reply_bot._enforce_chat_evidence("我预测主胜", obs, "你预测对了吗") == "我预测主胜"
    assert reply_bot._enforce_chat_evidence("我预测主胜", obs, "你之前说过什么") == "我预测主胜"
    # 明确索要原文才附
    out = reply_bot._enforce_chat_evidence("我预测主胜", obs, "把原话贴出来")
    assert "【消息原文" in out and "mid2" in out
    print("小助手自身消息召回 ✅")


def test_search_tokens_and_or_filter(monkeypatch):
    assert chat_tools._search_tokens("张永帅 Wing 花名 昵称") == ["张永帅", "Wing"]

    async def fake_resolve(cid):
        return "full-cid"

    async def fake_fetch(cid, kw, days, sender=""):
        return [
            {"messageId": "m1", "senderName": "biubiubiu",
             "createTime": "2026-12-02 10:47:40",
             "text": "我觉得可以叫翼帅，取了 Wing 的翼"},
            {"messageId": "m2", "senderName": "路人",
             "createTime": "2026-12-02 10:48:00", "text": "今天天气不错"},
        ], False

    monkeypatch.setattr(chat_tools, "resolve_full_cid", fake_resolve)
    monkeypatch.setattr(chat_tools, "_fetch_chat_msgs", fake_fetch)
    out = asyncio.run(chat_tools._tool_search_chat(
        {"keyword": "张永帅 Wing 花名 昵称", "days": 30}, {"chat_id": "c"}))
    assert "翼帅" in out and "今天天气不错" not in out
    print("多词检索 OR 过滤 ✅")


def test_query_candidates():
    c = reply_bot._query_candidates("张永帅 Wing 花名 昵称")
    assert c[0] == "张永帅 Wing 花名 昵称"
    assert "Wing" in c and "张永帅" in c
    assert reply_bot._query_candidates("Wing（张永帅）")[0] == "Wing"
    print("查询候选词 ✅")


def test_read_thread_or_filter(monkeypatch):
    async def fake_resolve(cid):
        return "full-cid"

    async def fake_fetch(cid, kw, days, sender=""):
        return [
            {"messageId": "m1", "senderName": "biubiubiu",
             "createTime": "2026-12-02 10:47:40",
             "text": "我觉得可以叫翼帅，取了 Wing 的翼"},
            {"messageId": "m2", "senderName": "路人",
             "createTime": "2026-12-02 10:48:00", "text": "今天天气不错"},
        ], False

    monkeypatch.setattr(chat_tools, "resolve_full_cid", fake_resolve)
    monkeypatch.setattr(chat_tools, "_fetch_chat_msgs", fake_fetch)
    out = asyncio.run(chat_tools._tool_read_message_thread(
        {"keyword": "张永帅 Wing 花名 昵称", "limit": 5}, {"chat_id": "c"}))
    assert "翼帅" in out and "今天天气不错" not in out
    print("read_message_thread OR 过滤 ✅")


def test_minutes_split_retry(monkeypatch):
    calls = []

    async def fake(cmd, timeout=30):
        q = cmd[cmd.index("--query") + 1] if "--query" in cmd else ""
        calls.append(q)
        if q == "张永帅":
            return {"data": {"minutes": [{
                "title": "张永帅 需求评审", "startTime": "2026-12-01 10:00:00",
                "taskUuid": "m1"}]}}
        return {"data": {"minutes": []}}

    monkeypatch.setattr(office_tools, "run_dws_json", fake)
    out = asyncio.run(office_tools._tool_search_minutes(
        {"query": "张永帅 纪要", "days": 30}, {}))
    assert "需求评审" in out and "张永帅" in calls
    print("纪要拆词重试 ✅")


def test_approval_split_retry(monkeypatch):
    calls = []

    async def fake(cmd, timeout=30):
        q = cmd[cmd.index("--query") + 1] if "--query" in cmd else ""
        calls.append(q)
        if q == "请假":
            return {"result": {"values": [{
                "title": "请假申请", "status": "RUNNING", "originatorName": "张三",
                "processInstanceId": "i1", "taskId": "t1"}]}}
        return {"result": {"values": []}}

    monkeypatch.setattr(office_tools, "run_dws_json", fake)
    out = asyncio.run(office_tools._tool_list_approvals(
        {"keyword": "请假 张三", "scope": "pending"}, {}))
    assert "请假申请" in out and "请假" in calls
    print("审批拆词重试 ✅")


def test_resolve_dm_group_owner(monkeypatch):
    async def fake_owner(cid):
        return "Soren（叶智强）"

    monkeypatch.setattr(chat_tools, "_group_owner_name", fake_owner)
    assert asyncio.run(chat_tools._resolve_dm_name("群主", {"chat_id": "c"})) == "Soren"
    assert asyncio.run(chat_tools._resolve_dm_name("赖福彬", {})) == "赖福彬"
    print("群主角色解析 ✅")


def test_send_dm_group_owner(monkeypatch):
    async def fake_owner(cid):
        return "Soren（叶智强）"

    captured = {}

    async def fake_run(cmd, timeout=30):
        captured["cmd"] = cmd
        return '{"failedCount":0,"actionCount":1}'

    monkeypatch.setattr(chat_tools, "_group_owner_name", fake_owner)
    monkeypatch.setattr(reply_bot, "run_dws", fake_run)
    out = asyncio.run(reply_bot._tool_send_dm(
        {"name": "群主", "text": "预测发你了"}, {"chat_id": "c"}))
    assert out == "已私聊发送成功" and "预测" not in out
    assert "Soren" in captured["cmd"]
    print("send_dm 群主解析 ✅")


def test_dm_privacy_guard():
    obs = [{"tool": "send_dm", "result": "已私聊发送成功"}]
    leaked = "主人，已经把原因私聊发给赖福彬了：成本低、出肉率高"
    assert reply_bot._enforce_dm_privacy(leaked, obs) == "已私聊发送成功。"
    assert reply_bot._enforce_dm_privacy("普通回答", []) == "普通回答"
    print("私聊隐私保护 ✅")


def test_send_dm_rejects_conditional_text():
    out = asyncio.run(reply_bot._tool_send_dm(
        {"name": "陈潘",
         "text": "如果预测对了，发送'今天去本十二吃饭'；如果没对，发送'对不起'（根据前两步结果动态填充）"},
        {"chat_id": "c"}))
    assert out.startswith("未发送")
    print("私聊条件文本拦截 ✅")




def test_group_owner_answer(monkeypatch):
    async def fake_owner(cid):
        return "叶智强"

    monkeypatch.setattr(chat_tools, "_group_owner_name", fake_owner)
    out = asyncio.run(chat_tools.maybe_answer_group_owner("c", "你再说一遍群主是谁"))
    assert "叶智强" in out
    # 性格提问不能误命中
    assert asyncio.run(chat_tools.maybe_answer_group_owner("c", "群主是什么性格")) is None
    print("群主是谁直答 ✅")


def test_intent_tool_whitelist():
    t = reply_bot._intent_allowed_tools({"intent": "person_profile", "confidence": 0.9}, True)
    assert "search_contact" in t and "trigger_build" not in t
    # 低置信 / 未知意图 / 需澄清 → 回全量
    assert reply_bot._intent_allowed_tools(
        {"intent": "person_profile", "confidence": 0.3}, True) is None
    assert reply_bot._intent_allowed_tools(
        {"intent": "unknown", "confidence": 0.9}, True) is None
    assert reply_bot._intent_allowed_tools(
        {"intent": "person_profile", "confidence": 0.9, "need_clarify": True}, True) is None
    # 复合问题跨域，回全量
    assert reply_bot._intent_allowed_tools(
        {"intent": "person_profile", "confidence": 0.9,
         "sub_questions": [{"text": "a"}, {"text": "b"}]}, True) is None
    # 非管理员会剔除 owner-only 工具
    assert reply_bot._intent_allowed_tools(
        {"intent": "action", "confidence": 0.9}, False) == {"jenkins_log"}
    # action 再按动作词细分
    assert reply_bot._intent_allowed_tools(
        {"intent": "action", "confidence": 0.9}, True,
        "把刚才的预测私聊发给群主") == {"send_dm", "send_group_message"}
    build_tools = reply_bot._intent_allowed_tools(
        {"intent": "action", "confidence": 0.9}, True, "触发 lfb-purchase dev 构建")
    assert "trigger_build" in build_tools and "send_dm" not in build_tools
    cat = reply_bot._planner_catalog(True, t)
    assert "search_contact" in cat and "trigger_build" not in cat
    print("意图工具白名单 ✅")


def test_product_links(tmp_path, monkeypatch):
    f = tmp_path / "product_links.json"
    monkeypatch.setattr(product_links, "PRODUCT_LINKS_FILE", str(f))
    monkeypatch.setattr(product_links, "_product_links_cache", None)
    # 管理员新增
    out = asyncio.run(reply_bot.maybe_answer_product_link(
        "c", "u", "产品链接 两步路 https://lanhuapp.com/x", "", True))
    assert "已记录" in out and "lanhuapp.com/x" in out
    # 群友按产品名查询（含口语「的蓝湖链接」）
    out = asyncio.run(reply_bot.maybe_answer_product_link(
        "c", "u", "两步路的蓝湖链接发我", "", False))
    assert "https://lanhuapp.com/x" in out
    # 非管理员不能新增
    out = asyncio.run(reply_bot.maybe_answer_product_link(
        "c", "u", "配置产品链接 其他 https://lanhuapp.com/y", "", False))
    assert "管理员" in out
    # 无关问题不拦截
    assert asyncio.run(reply_bot.maybe_answer_product_link(
        "c", "u", "今天天气怎么样", "", False)) is None
    print("产品链接目录 ✅")




def test_leader_name_guard():
    q = "窦凯是谁，是不是老板"
    assert asyncio.run(reply_bot.maybe_answer_leader_question(
        "c", "邹京龙", q, sender_id="u")) is None
    m = reply_bot.OTHER_LEADER_RE.search("窦凯的老板是谁")
    assert m and m.group(1) == "窦凯"
    assert not reply_bot._plausible_person_name("是不是")
    assert reply_bot._plausible_person_name("窦凯")
    print("人名解析防误判 ✅")


def test_profile_no_department_hallucination():
    obs = ("姓名：Kevin（窦凯）\n职位：董事长\n部门：董办 / 采购部 / 产品中心\n"
           "角色：主管、子管理员\n直属主管：钉钉通讯录未维护")
    out = reply_bot._render_profile_answer("窦凯", obs, "窦凯是谁，是不是老板", "邹京龙")
    assert "董事长" in out
    assert "老板" in out
    assert "你所在采购部" not in out
    print("档案回答不臆测提问者部门 ✅")


def test_slots_and_fact_contract():
    s = reply_bot._extract_slots("窦凯是谁，是不是老板", "邹京龙")
    assert s["intent"] == "person_fact" and s["target"] == "窦凯"
    s2 = reply_bot._extract_slots("我的主管是谁", "邹京龙")
    assert s2["intent"] == "leader" and s2["target"] == "本人"
    assert reply_bot._is_person_fact_question("窦凯是谁")
    assert reply_bot._is_person_fact_question("我的部门是什么")
    assert not reply_bot._is_person_fact_question("明天天气怎么样")
    sys_text = reply_bot.build_messages("slot_test", "邹京龙", "窦凯是谁，是不是老板")[0]["content"]
    assert "本轮槽位" in sys_text and "窦凯" in sys_text
    assert "证据合同" in sys_text and "历史对话" in sys_text
    print("槽位与事实合同注入 ✅")


def test_grounding_verify():
    obs = [{"step": 1, "tool": "user_detail", "args": {"name": "窦凯"}, "purpose": "档案",
            "result": ("姓名：Kevin（窦凯）\n职位：董事长\n部门：董办 / 采购部 / 产品中心\n"
                       "角色：主管、子管理员")}]
    assert not reply_bot.verify_grounding(
        "窦凯是董事长，部门：董办 / 采购部 / 产品中心。", obs, "邹京龙")
    bad = reply_bot.verify_grounding(
        "窦凯是董事长，也是你所在采购部的上级负责人。", obs, "邹京龙")
    assert bad and any("采购部" in b for b in bad)
    # 证据外的职位必须被拦下
    bad2 = reply_bot.verify_grounding("窦凯的职位：首席科学家", obs, "邹京龙")
    assert bad2
    print("生成后证据校验 ✅")


def test_grounded_fallback_and_evidence_gate():
    obs = [{"step": 1, "tool": "user_detail", "args": {"name": "窦凯"}, "purpose": "档案",
            "result": ("姓名：Kevin（窦凯）\n职位：董事长\n部门：董办 / 采购部 / 产品中心\n"
                       "角色：主管、子管理员")}]
    ans = reply_bot._grounded_fallback("窦凯是谁，是不是老板", obs, "邹京龙")
    assert "董事长" in ans and "你所在采购部" not in ans
    # 拒绝/超时结果不能当证据
    assert not reply_bot._evidence_ok("只有管理员能查询他人的主管/汇报线")
    assert not reply_bot._evidence_ok("工具执行超时（>90s），请如实告知用户本次查询失败")
    assert reply_bot._evidence_ok(reply_bot.TOOL_GUARD_PREFIX + "\n姓名：Kevin（窦凯）")
    print("证据门禁与模板兜底 ✅")


def test_structured_tool_result():
    raw = ("姓名：Kevin（窦凯）\n职位：董事长\n部门：董办 / 采购部 / 产品中心\n"
           "角色：主管、子管理员\n直属主管：钉钉通讯录未维护")
    s = reply_bot._structured_obs("user_detail", {"name": "窦凯"}, raw, True)
    assert s["ok"] and s["tool"] == "user_detail"
    assert s["subject"] == "窦凯" and s["source"] == "钉钉通讯录"
    assert s["fields"]["职位"] == "董事长"
    assert "采购部" in s["fields"]["部门"]
    rendered = reply_bot._render_structured_obs(s)
    assert "主体: 窦凯" in rendered and "作用域" in rendered and "原始结果" in rendered
    assert "部门（仅指 窦凯）" in rendered
    assert reply_bot._evidence_ok(reply_bot.TOOL_GUARD_PREFIX + "\n" + rendered)
    # search_contact 的管道格式也要解析出字段
    c = reply_bot._structured_obs(
        "search_contact", {"name": "赖福彬"},
        "查到以下人员（仅公开字段）：\n- Felix(赖福彬) | 职位: 前端开发工程师", True)
    assert c["fields"]["职位"] == "前端开发工程师"
    # 未找到属于“无证据”，不能被结构化
    assert not reply_bot._evidence_ok("没有找到「窦凯」的通讯录档案")
    print("工具结果结构化 ✅")


def test_role_query_detection():
    assert reply_bot._extract_role_query("行政主管是谁") == "行政主管"
    assert reply_bot._extract_role_query("谁是HRBP") == "HRBP"
    assert reply_bot._extract_role_query("有哪些前端工程师") == "前端工程师"
    assert reply_bot._extract_role_query("我的主管是谁") == ""
    assert reply_bot._extract_role_query("窦凯的主管是谁") == ""
    slots = reply_bot._extract_slots("行政主管是谁", "邹京龙")
    assert slots["intent"] == "role_fact" and "行政主管" in slots["target"]
    assert asyncio.run(reply_bot.maybe_answer_person_profile(
        "c", "邹京龙", "行政主管是谁", sender_id="u")) is None
    print("岗位查询意图识别 ✅")


def test_role_search_rendering():
    old = directory_tools.run_dws_json

    async def fake(args, timeout=60):
        return {"result": [
            {"name": "Judy(张慧)", "title": "<red>行政主管</red>", "userId": "u1"},
            {"name": "Merry(钟小翠)", "title": "<red>行政主管</red>", "userId": "u2"},
            {"name": "Samantha(宋筱婷)", "title": "<red>行政主管</red>", "userId": "u3"},
            {"name": "路人", "title": "前端工程师", "userId": "u4"},
        ]}

    directory_tools.run_dws_json = fake
    try:
        out = asyncio.run(reply_bot._tool_search_contact({"role": "行政主管"}, {}))
    finally:
        directory_tools.run_dws_json = old
    assert "查到 3 位" in out
    for name in ("Judy", "Merry", "Samantha"):
        assert name in out
    assert "路人" not in out  # 职位不匹配的人必须过滤掉
    print("岗位检索与结果过滤 ✅")


def test_iso_cst():
    assert reply_bot._iso_cst("2026-12-02 14:00") == "2026-12-02T14:00:00+08:00"
    assert reply_bot._iso_cst("2026/12/2") == "2026-12-02T09:00:00+08:00"
    assert reply_bot._iso_cst("2026-12-02T14:00:00+08:00") == "2026-12-02T14:00:00+08:00"
    assert reply_bot._iso_cst("") == ""
    print("时间归一化 ✅")


def _patch(module, monkey_json=None, monkey_dws=None, monkey_resolve=None):
    old = {}
    if monkey_json:
        old["run_dws_json"] = module.run_dws_json
        module.run_dws_json = monkey_json
    if monkey_dws:
        old["run_dws"] = module.run_dws
        module.run_dws = monkey_dws
    if monkey_resolve:
        old["resolve_full_cid"] = module.resolve_full_cid
        module.resolve_full_cid = monkey_resolve
    return module, old


def _restore(old):
    module, values = old
    for key, value in values.items():
        setattr(module, key, value)


def test_create_calendar_event_conflict_and_dry_run():
    calls = []

    async def fake_json(args, timeout=60):
        calls.append(list(args))
        return {"ok": True, "data": {"events": [
            {"summary": "现有评审会",
             "start": {"dateTime": "2026-12-02T14:00:00+08:00"},
             "end": {"dateTime": "2026-12-02T15:00:00+08:00"}}]}}

    async def fake_dws(args, timeout=60):
        fake_dws.last = list(args)
        calls.append(list(args))
        return '{"ok": true, "eventId": "e1"}'

    old = _patch(office_tools, fake_json, fake_dws)
    try:
        out = asyncio.run(reply_bot._tool_create_calendar_event(
            {"title": "周会", "start": "2026-12-02T14:30:00+08:00",
             "end": "2026-12-02T15:30:00+08:00"}, {}))
    finally:
        _restore(old)
    assert "冲突" in out and "现有评审会" in out
    assert all("+book" not in c for c in calls)  # 冲突未创建
    # 无冲突 + dry-run：不真正创建，邀请人走 --with
    async def no_conflict(args, timeout=60):
        return {"ok": True, "data": {"events": []}}

    old = _patch(office_tools, no_conflict, fake_dws)
    try:
        out = asyncio.run(reply_bot._tool_create_calendar_event(
            {"title": "周会", "start": "2026-12-02T10:00:00+08:00",
             "end": "2026-12-02T11:00:00+08:00", "attendees": "张三，李四",
             "dry_run": 1}, {}))
    finally:
        _restore(old)
    assert "[DRY-RUN]" in out and "张三" in out
    assert "--dry-run" in fake_dws.last and "--with" in fake_dws.last
    assert "张三,李四" in fake_dws.last
    print("建日程：冲突拦截 + 干跑邀请 ✅")


def test_send_group_message_tool():
    async def fake_resolve(cid):
        return "cidFULL=="

    async def fake_dws(args, timeout=60):
        fake_dws.last = list(args)
        return '{"ok": true, "messageId": "m1"}'

    old = _patch(chat_tools, monkey_dws=fake_dws, monkey_resolve=fake_resolve)
    try:
        out = asyncio.run(reply_bot._tool_send_group_message(
            {"text": "结果已生成"}, {"chat_id": "cidTail=="}))
        empty = asyncio.run(reply_bot._tool_send_group_message({}, {"chat_id": "cidTail=="}))
        no_cid = asyncio.run(reply_bot._tool_send_group_message({"text": "x"}, {}))
    finally:
        _restore(old)
    assert "已发送到当前群" in out
    assert "--group" in fake_dws.last and "cidFULL==" in fake_dws.last
    assert "请提供" in empty and "无法获取当前群" in no_cid
    print("群消息发送工具 ✅")


def test_read_message_thread_tool():
    async def fake_json(args, timeout=60):
        return {"messages": [{
            "messageId": "m1", "sender": "张三", "createTime": "2026-12-01 10:00:00",
            "text": "原消息",
            "quotedMessages": [{"messageId": "m0", "sender": "李四", "text": "被引用的消息"}]}]}

    old = _patch(chat_tools, fake_json)
    try:
        out = asyncio.run(reply_bot._tool_read_message_thread({"message_id": "m1"}, {}))
    finally:
        _restore(old)
    assert "原消息" in out and "被引用的消息" in out and "引用 →" in out
    print("按 messageId 读取引用链 ✅")


def test_create_todo_tool():
    calls = []

    async def fake_dws(args, timeout=60):
        calls.append(list(args))
        return '{"ok": true, "taskId": "t1"}'

    old = _patch(office_tools, monkey_dws=fake_dws)
    try:
        mine = asyncio.run(reply_bot._tool_create_todo({"title": "写周报"}, {}))
        assign = asyncio.run(reply_bot._tool_create_todo(
            {"title": "整理数据", "assignee": "张三", "due": "2026-12-02 18:00"}, {}))
        empty = asyncio.run(reply_bot._tool_create_todo({}, {}))
    finally:
        _restore(old)
    assert "已给你创建待办" in mine and "+remind" in calls[0]
    assert "张三" in assign and "+assign" in calls[1] and "--due" in calls[1]
    assert "请提供待办内容" in empty and len(calls) == 2
    print("待办创建工具 ✅")


def test_write_tools_owner_only():
    member = {"sender": "路人甲", "sender_id": "u999"}
    for name in ("create_calendar_event", "send_group_message", "create_todo",
                 "list_approvals", "approval_detail", "handle_approval", "submit_leave"):
        assert "仅管理员" in reply_bot.tool_denied(name, {}, member), name
    assert not reply_bot.tool_denied("read_message_thread", {}, member)  # 读群消息允许
    print("写工具仅管理员 ✅")


def test_list_approvals_tool():
    async def fake_json(args, timeout=60):
        return {"success": True, "result": {"values": [{
            "title": "Carter（邹京龙）提交的HR-015补卡申请流程",
            "status": "RUNNING", "originatorName": "Carter（邹京龙）",
            "processCreateTime": "1795700795000",
            "processInstanceId": "inst-1", "taskId": "task-9",
        }]}}

    old = _patch(office_tools, fake_json)
    try:
        out = asyncio.run(reply_bot._tool_list_approvals({"scope": "pending"}, {}))
        empty = asyncio.run(reply_bot._tool_list_approvals({"scope": "cc"}, {}))
    finally:
        _restore(old)
    assert "待我处理（1 条）" in out and "补卡申请流程" in out
    assert "inst-1" in out and "task-9" in out and "审批中" in out
    assert "抄送我的（1 条）" in empty  # 同一 mock 数据，验证 scope 标签切换
    print("审批列表查询 ✅")


def test_approval_detail_tool():
    async def fake_json(args, timeout=60):
        if "detail" in args:
            return {"errcode": 0, "result": {
                "title": "HR-001休假申请流程", "status": "RUNNING",
                "originatorName": "Carter（邹京龙）", "createTime": 1795700795000,
                "formValueVOS": [{"name": "请假事由", "value": "家中有事"},
                                 {"name": "空字段", "value": "[]"}]}}
        return {"success": True, "result": {"taskIdList": [{"taskId": 105298441192}]}}

    old = _patch(office_tools, fake_json)
    try:
        out = asyncio.run(reply_bot._tool_approval_detail({"instance_id": "inst-1"}, {}))
    finally:
        _restore(old)
    assert "请假事由：家中有事" in out and "空字段" not in out
    assert "105298441192" in out and "审批中" in out
    print("审批详情读取 ✅")


def test_handle_approval_tool():
    calls = []

    async def fake_json(args, timeout=60):
        return {"success": True, "result": {"taskIdList": [{"taskId": 777}]}}

    async def fake_dws(args, timeout=60):
        calls.append(list(args))
        return '{"success": true, "result": true}'

    old = _patch(office_tools, fake_json, fake_dws)
    try:
        ok = asyncio.run(reply_bot._tool_handle_approval(
            {"instance_id": "inst-1", "action": "approve", "remark": "同意"}, {}))
        rej = asyncio.run(reply_bot._tool_handle_approval(
            {"instance_id": "inst-1", "action": "reject", "task_id": "888"}, {}))
        bad = asyncio.run(reply_bot._tool_handle_approval(
            {"instance_id": "inst-1", "action": "nope"}, {}))
    finally:
        _restore(old)
    assert "已同意审批" in ok and "approve" in calls[0] and "777" in calls[0]
    assert "--yes" in calls[0] and "同意" in calls[0]
    assert "已拒绝审批" in rej and "reject" in calls[1] and "888" in calls[1]
    assert "action 只能是" in bad and len(calls) == 2
    print("审批同意/拒绝 ✅")


def test_leave_time_format():
    f = reply_bot._leave_time
    assert f("2026-12-03 09:00", "hour") == "2026-12-03 09:00"
    assert f("2026-12-03 09:00", "day") == "2026-12-03"
    assert f("2026-12-03 上午", "halfDay") == "2026-12-03 上午"
    assert f("2026-12-03 09:00", "halfDay") == ""  # 缺上下午必须追问
    c = reply_bot._leave_check_time
    assert c("2026-12-03", "day", True) == "2026-12-03 00:00"
    assert c("2026-12-03", "day", False) == "2026-12-03 23:59"
    assert c("2026-12-03 上午", "halfDay", True) == "2026-12-03 00:00"
    assert c("2026-12-03 下午", "halfDay", False) == "2026-12-03 23:59"
    assert c("2026-12-03 09:00", "hour", True) == "2026-12-03 09:00"
    print("请假时间口径 ✅")


def test_video_queue_full_detect():
    assert reply_bot._video_queue_full(503, "")
    assert reply_bot._video_queue_full(400, '{"code":"video_queue_full"}')
    assert not reply_bot._video_queue_full(400, '{"code":"bad_request"}')
    print("视频排队满识别 ✅")


def test_card_option_parse():
    rb = reply_bot
    assert rb._card_option_from_ctx({"option_index": "1"}, ["A", "B", "C"]) == "B"
    assert rb._card_option_from_ctx({"option_text": "何时开始?"}, []) == "何时开始?"
    ctx = {"answers": '{"q0":{"selected":["o1"]}}',
           "questions": '[{"id":"q0","options":[{"id":"o1","label":"明天"}]}]'}
    assert rb._card_option_from_ctx(ctx, []) == "明天"
    assert rb._card_option_from_ctx({}, []) == ""
    assert rb._card_actor_ok("", "asker1") and rb._card_actor_ok("123", "abc")
    assert rb._card_actor_ok("abc", "abc") and not rb._card_actor_ok("111", "222")
    print("卡片点选解析 ✅")


def test_worker_queue_fifo():
    import asyncio as aio
    rb = reply_bot
    seen, notices = [], []

    async def fake_handle(evt, q):
        seen.append(q)
        await aio.sleep(0.05)

    async def fake_send(chat_id, text, *a, **k):
        notices.append(text)

    async def fake_mark_busy(chat_id):
        async with rb.state_lock:
            if chat_id in rb.busy_convs:
                return False
            rb.busy_convs.add(chat_id)
            return True

    old = (rb.handle_event, rb.try_mark_busy, rb.send_reply, rb.state_lock,
           rb.busy_convs, rb.group_pending, rb._queue_notice_at)
    rb.handle_event, rb.try_mark_busy, rb.send_reply = fake_handle, fake_mark_busy, fake_send
    rb.state_lock = aio.Lock()
    rb.busy_convs, rb.group_pending, rb._queue_notice_at = set(), {}, {}
    try:
        async def run():
            q = aio.Queue()
            tasks = [aio.create_task(rb.worker(q)) for _ in range(3)]
            q.put_nowait(({"conversation_id": "c1", "sender": "A"}, "q1"))
            await aio.sleep(0.01)
            q.put_nowait(({"conversation_id": "c1", "sender": "B"}, "q2"))
            q.put_nowait(({"conversation_id": "c1", "sender": "C"}, "q3"))
            for _ in range(100):
                if len(seen) >= 3:
                    break
                await aio.sleep(0.02)
            for t in tasks:
                t.cancel()
            for t in tasks:
                try:
                    await t
                except BaseException:
                    pass

        aio.run(run())
    finally:
        (rb.handle_event, rb.try_mark_busy, rb.send_reply, rb.state_lock,
         rb.busy_convs, rb.group_pending, rb._queue_notice_at) = old
    assert sorted(seen) == ["q1", "q2", "q3"], seen  # 三问都被处理，不再丢弃
    assert any("已排队" in n for n in notices), notices
    print("同群排队 FIFO ✅")


def test_redpacket_answer_deterministic():
    rb = reply_bot
    assert rb._is_redpacket_msg({"text": "[红包]工作优秀，特此嘉奖！ url: url"})
    assert not rb._is_redpacket_msg({"text": "@biubiubiu 群里今天谁发了红包"})
    assert rb.REDPACKET_QUERY_RE.search("本群里今天谁发了红包")
    assert not rb.REDPACKET_QUERY_RE.search("发一个红包给家存 2毛钱的")
    day = rb._current_dt().strftime("%Y-%m-%d")

    async def fake_resolve(cid):
        return "cidFULL=="

    async def fake_fetch(full, kw, days, sender=""):
        return ([
            {"messageId": "m1", "createTime": f"{day} 17:19:30", "sender": "梁家存",
             "text": "[红包]工作优秀，特此嘉奖！ url: url"},
            {"messageId": "m2", "createTime": f"{day} 17:23:00", "sender": "biubiubiu",
             "text": "共找到12条记录，展示前10条：谁发了红包"},
            {"messageId": "m3", "createTime": f"{day} 17:39:51", "sender": "邹京龙",
             "text": "[红包]工作优秀，特此嘉奖！ url: url"},
        ], False)

    old = (rb.resolve_full_cid, rb._fetch_chat_msgs)
    rb.resolve_full_cid, rb._fetch_chat_msgs = fake_resolve, fake_fetch
    try:
        out = asyncio.run(rb.maybe_answer_redpacket("c", "邹京龙", "本群里今天谁发了红包"))
        none = asyncio.run(rb.maybe_answer_redpacket("c", "邹京龙", "帮我总结下这周工作"))
    finally:
        (rb.resolve_full_cid, rb._fetch_chat_msgs) = old
    assert "邹京龙" in out and "梁家存" in out and "biubiubiu" not in out
    assert "2 人" in out
    assert none is None
    print("红包统计确定性回答 ✅")


def test_unspoken_answer_three_steps():
    rb = reply_bot
    assert rb.UNSPOKEN_QUERY_RE.search("本群里今天谁没有发过信息")
    assert rb.UNSPOKEN_QUERY_RE.search("群里谁没说话")
    assert not rb.UNSPOKEN_QUERY_RE.search("本群里今天谁发了红包")
    day = rb._current_dt().strftime("%Y-%m-%d")

    async def fake_resolve(cid):
        return "cidFULL=="

    async def fake_roster(full):
        return ({"title": "创通前端小分队", "ownerNick": "叶智强"},
                [{"name": "Carter（邹京龙）", "nick": "邹京龙", "role": "普通成员"},
                 {"name": "Soren（叶智强）", "nick": "叶智强", "role": "群主"},
                 {"name": "Felix（赖福彬）", "nick": "赖福彬", "role": "普通成员"},
                 {"name": "Cole（梁家存）", "nick": "梁家存", "role": "普通成员"}],
                [{"name": "智能小助手"}, {"name": "biubiubiu"}], True)

    async def fake_day(full, d):
        return ([{"sender": "邹京龙"}, {"sender": "赖福彬"}, {"sender": "智能小助手"}], True)

    old = (rb.resolve_full_cid, rb._group_roster, rb._day_messages)
    rb.resolve_full_cid, rb._group_roster, rb._day_messages = fake_resolve, fake_roster, fake_day
    try:
        out = asyncio.run(rb.maybe_answer_unspoken("c", "邹京龙", "本群里今天谁没有发过信息"))
        none = asyncio.run(rb.maybe_answer_unspoken("c", "邹京龙", "帮我写个周报"))
    finally:
        (rb.resolve_full_cid, rb._group_roster, rb._day_messages) = old
    assert "创通前端小分队" in out and "群主 叶智强" in out and "成员 4 人" in out
    assert "机器人不计入发言统计" in out
    assert "叶智强" in out and "梁家存" in out  # 未发言两人
    assert "邹京龙" in out and "赖福彬" in out  # 已发言
    assert "智能小助手" not in out  # 机器人不参与比对
    assert none is None
    print("未发言三步核对 ✅")


def test_human_like_reasoning_gate():
    rb = reply_bot
    block = rb._observations_block(
        {"goal": "核对群成员发言情况", "unknowns": ["群成员名单", "今天发言人"]},
        [{"step": 1, "tool": "list_group_members", "args": {}, "purpose": "拿全量成员",
          "result": "4 人 + 4 机器人"}])
    assert "需要查清的未知项" in block and "群成员名单" in block
    assert "没查到" in block  # 要求如实交代查不到的部分
    out = asyncio.run(rb.ensure_answer_complete(
        "c", "邹京龙", "帮我查一下A以及B有几个人", "A 的情况我已经查到了。",
        {"intent": "general", "sub_questions": [
            {"text": "A是什么", "answer_type": "text"},
            {"text": "B有几个人", "answer_type": "count"}]}))
    assert "暂时没拿到可靠信息" in out
    # 复合问题不能被单点处理器截胡
    assert rb._is_single_topic("本群里今天谁没有发过信息")
    assert not rb._is_single_topic(
        "查下我主管是谁，还有我们组今天谁没说话，另外把11月绩效文档找出来")
    print("像人一样思考的质检门 ✅")


if __name__ == "__main__":
    test_cache()
    test_mask()
    test_pick_find()
    test_registry()
    test_search_web_registered_and_fallback()
    test_run_tool_validation()
    test_clean_still_ok()
    test_leader_name_guard()
    test_profile_no_department_hallucination()
    test_slots_and_fact_contract()
    test_grounding_verify()
    test_grounded_fallback_and_evidence_gate()
    test_structured_tool_result()
    test_role_query_detection()
    test_role_search_rendering()
    test_iso_cst()
    test_create_calendar_event_conflict_and_dry_run()
    test_send_group_message_tool()
    test_read_message_thread_tool()
    test_create_todo_tool()
    test_write_tools_owner_only()
    test_list_approvals_tool()
    test_approval_detail_tool()
    test_handle_approval_tool()
    test_leave_time_format()
    test_video_queue_full_detect()
    test_card_option_parse()
    test_worker_queue_fifo()
    test_redpacket_answer_deterministic()
    test_unspoken_answer_three_steps()
    test_human_like_reasoning_gate()
    print("\n全部 M2b 单测通过 ✅")
