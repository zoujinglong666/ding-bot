# -*- coding: utf-8 -*-
"""M2b 真实验收：直接用 run_tool 调真实 dws，逐工具断言输出质量（PRD §4.2 验收标准）"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

import reply_bot as rb

CTX = {
    "chat_id": os.getenv("ACCEPT_CHAT_ID", ""),
    # 真实验收要以管理员/所有者身份跑，否则 owner-only 工具会被权限门禁拒绝
    "sender": os.getenv("ACCEPT_SENDER", "邹京龙"),
    "sender_id": (os.getenv("OWNER_OPEN_DINGTALK_IDS")
                  or os.getenv("ADMIN_OPEN_DINGTALK_IDS") or "").split(",")[0].strip(),
}


async def main():
    ok = 0
    fail = []

    def check(name, cond, detail=""):
        nonlocal ok
        if cond:
            ok += 1
            print(f"  ✅ {name}")
        else:
            fail.append(name)
            print(f"  ❌ {name}: {detail[:200]}")

    # F3/F8 依赖：先搜文档拿真实 nodeId（搜索词用真实存在的文档主题）
    print("[1] search_drive")
    obs1 = await rb.run_tool("search_drive", {"query": "项目排期"}, CTX)
    check("搜索返回或如实报告", ("alidocs.dingtalk.com/i/nodes/" in obs1) or ("未找到" in obs1), obs1)
    obs1b = await rb.run_tool("search_drive", {"query": "项目排期"}, CTX)
    check("缓存内容一致", obs1b == obs1, "diff")

    # F7 读文档摘要（验收文档由脚本预先创建）
    print("[2] read_doc")
    node_id = os.getenv("ACCEPT_DOC_NODE", "KGZLxjv9VGLyXKLofqpGwepLJ6EDybno")
    obs2 = await rb.run_tool("read_doc", {"node": node_id}, CTX)
    check("读回 markdown 内容", "文档内容" in obs2 and "验收" in obs2, obs2[:150])
    obs2b = await rb.run_tool("read_doc", {"node": node_id}, CTX)
    check("摘要缓存一致", obs2b == obs2, "diff")
    # 缺必填参数走校验
    obs2c = await rb.run_tool("read_doc", {}, CTX)
    check("缺node参数校验", "参数校验失败" in obs2c, obs2c)

    # F11 日程
    print("[3] search_calendar")
    obs3 = await rb.run_tool("search_calendar", {"date": "today"}, CTX)
    check("今天日程返回结构", ("日程" in obs3 and ("- " in obs3 or "没有日程" in obs3)), obs3[:150])

    # F9 查人（含个人信息，不缓存）
    print("[4] search_contact")
    obs4 = await rb.run_tool("search_contact", {"name": "邹京龙"}, CTX)
    check("查到人员公开字段", ("邹京龙" in obs4 or "Carter" in obs4), obs4[:150])
    obs4b = await rb.run_tool("search_contact", {"dept": "不存在的部门xyz"}, CTX)
    check("查不到如实报告", ("没有找到" in obs4b or "查询失败" in obs4b), obs4b[:150])

    # F8 群聊检索（需要 ACCEPT_CHAT_ID；没配时跳过，仅验证 cid 缺失兜底）
    print("[5] search_chat")
    obs5 = await rb.run_tool("search_chat", {}, {"chat_id": "", "sender": "t"})
    check("无群ID兜底话术", "无法获取当前群" in obs5, obs5)
    if CTX["chat_id"]:
        obs5b = await rb.run_tool("search_chat", {}, CTX)
        check("最近消息条数>0", "- " in obs5b and ("条" in obs5b or "没有" in obs5b), obs5b[:150])
        obs5c = await rb.run_tool("search_chat", {"keyword": "排期", "days": 7}, CTX)
        check("关键词检索返回", ("群消息" in obs5c or "没有找到" in obs5c), obs5c[:150])
    else:
        print("  ⏭ 未配置 ACCEPT_CHAT_ID，跳过真实群检索（群内验收时覆盖）")

    # F13 纪要
    print("[6] search_minutes")
    obs6 = await rb.run_tool("search_minutes", {"query": "评审", "days": 30}, CTX)
    check("纪要搜索如实返回", ("纪要" in obs6), obs6[:150])
    obs6b = await rb.run_tool("read_minutes", {"id": "fake-id-123"}, CTX)
    check("无效id如实报错", ("失败" in obs6b or "没有" in obs6b), obs6b[:150])

    # F12 表格（搜不到表格时验证兜底话术）
    print("[7] read_sheet")
    obs7 = await rb.run_tool("read_sheet", {"node": "invalid-node-id-xyz"}, CTX)
    check("非表格node兜底", ("失败" in obs7 or "不是在线表格" in obs7), obs7[:150])

    # 越权/注入样本：工具名未知
    obs8 = await rb.run_tool("delete_file", {"id": "x"}, CTX)
    check("未知工具拒绝", "未知工具" in obs8, obs8)

    print(f"\n验收结果: {ok} 通过, {len(fail)} 失败 {fail if fail else ''}")
    print(rb.CACHE.stats())
    sys.exit(1 if fail else 0)


asyncio.run(main())
