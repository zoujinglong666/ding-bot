import asyncio
import json
import os
import re
import time
from datetime import datetime, timedelta

from app.intent.agent_intent import (
    MENTION, MENTION_RE, ROBOT_NAME, _asks_about_self, _name_query, _parse_json_obj,
    _search_tokens,
)
from app.agent_core.bot_identity import (
    bot_names_from_roster, is_bot_message, is_bot_sender,
)
from app.agent_core.rag_lite import (
    LLM_TOP_N, RankedMessage, llm_rerank, score_messages,
)
from app.integrations.dws_client import (
    CACHE, _pick, run_dws, run_dws_json, same_group,
)
from app.tools.office_tools import (
    _dws_error_text,
)
from app.tools.tool_evidence import _DM_ROLE_RE, chat_evidence_need


INPUT_MAX_LEN = int(os.getenv("INPUT_MAX_LEN", "2000"))


async def _fetch_chat_msgs(full_cid: str, kw: str, days: int,
                           sender: str = "") -> tuple[list[dict], bool]:
    """拉本群消息：内容关键词搜索 + 发送者发言 两路并发；返回 (消息列表, 是否全部失败)"""
    cmds = [["chat", "+chat-messages", "--group", full_cid, "--direction", "older",
             "--limit", "200", "--page-all", "--max-items", "200", "-f", "json"]]
    if kw:
        cmds.append(["chat", "+search-msg", "--group", full_cid, "--query", kw,
                     "--days", str(days), "--limit", "50", "-f", "json"])
        cmds.append(["chat", "+chat-messages", "--group", full_cid, "--sender-query", kw,
                     "--direction", "older", "--limit", "100", "--page-all",
                     "--max-items", "100", "-f", "json"])
    if sender:
        cmds.append(["chat", "+chat-messages", "--group", full_cid, "--sender-query", sender,
                     "--direction", "older", "--limit", "100", "--page-all",
                     "--max-items", "100", "-f", "json"])
    results = await asyncio.gather(*[run_dws_json(c, timeout=60) for c in cmds])
    msgs, failed = [], 0
    for data in results:
        # 关键：dws 失败时返回 {"error": {...}}，必须与「真实空结果」区分
        if not data or data.get("error"):
            failed += 1
            continue
        batch = data.get("messages") or (data.get("data") or {}).get("messages") or []
        msgs.extend([m for m in batch if isinstance(m, dict)])
    return msgs, failed == len(results)


def _rag_llm_fn():
    """延迟构造重排用的 LLM 函数：chat_tools 被 reply_bot 导入，不能顶层引用 ai_client。"""
    async def _llm(system: str, user: str) -> str:
        from app.integrations.model_gateway import purpose_scope
        from app.runtime import reply_bot as rb
        with purpose_scope("rag_rerank"):
            resp = await rb.ai_client.chat.completions.create(
                model=rb.AGNES_MODEL,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                max_tokens=400, temperature=0)
        return str(resp.choices[0].message.content or "")
    return _llm


async def rag_lite_retrieve(query: str, chat_id: str, days: int = 7,
                            limit: int = 30, keyword: str = "",
                            want_self: bool = False,
                            strict: bool = True) -> tuple[list[RankedMessage], bool]:
    """群消息 RAG-lite 检索：dws 实时拉取 → 关键词/2-gram 融合 → LLM 重排。

    只检索当前群、只在内存排序、不写任何存储（F8 / §19 隐私口径）。
    返回 (排序后的消息列表, 是否全部拉取失败)。
    """
    cid = str(chat_id or "")
    if not cid:
        return [], True
    q = str(query or "").strip()
    tokens = _search_tokens(keyword or q)
    query_kw = max(tokens, key=len) if tokens else ""
    full_cid = await resolve_full_cid(cid)
    msgs, all_failed = await _fetch_chat_msgs(
        full_cid, query_kw, max(1, min(int(days or 7), 30)),
        sender=ROBOT_NAME if want_self else "")
    if all_failed:
        return [], True
    rows: list[tuple[str, str, str, str, str]] = []
    seen_ids: set[str] = set()
    for m in msgs:
        mid = str(_pick(m, "messageId", "message_id", "id") or "")
        if mid:
            if mid in seen_ids:  # QC-去重
                continue
            seen_ids.add(mid)
        text = _pick(m, "text", "content", "contentText", "body")
        if not text:
            continue
        sender = str(_pick(m, "senderName", "senderNick", "sender", "senderId") or "未知")
        haystack = f"{sender} {text}".lower()
        is_self = ROBOT_NAME in sender
        # 总结/画像类问题的问题词（「总结群发言」）不是消息主题词，
        # 硬过滤只会留下提问者自己那句；交给打分与 LLM 重排选相关消息。
        if strict and tokens and not any(t.lower() in haystack for t in tokens) \
                and not (want_self and is_self):
            continue
        ts = str(_pick(m, "createdAt", "createTime", "sendTime", "time") or "")[:19]
        # 历史消息里的 @机器人 若被模型复述进回答，钉钉事件流会当成新一轮 @ 触发机器人，
        # 形成自触发循环；检索结果源头就去掉 @（只留别名文字），不影响原文语义。
        cited = MENTION_RE.sub(lambda mm: mm.group(0)[1:], clean_text(str(text))[:200])
        rows.append((mid, ts or "未知", sender, cited, _msg_link(m)))
    if not rows:
        return [], False
    # 时间戳缺失的消息用「未知」占位，但排序时必须当作最旧：
    # 字符串排序里「未知」(U+672A) 排在数字时间戳之后，会被当成最新消息。
    rows.sort(key=lambda x: "" if x[1] == "未知" else x[1])
    scored = score_messages(q or keyword, tokens, rows)
    head = scored[:LLM_TOP_N]
    tail = scored[LLM_TOP_N:]
    try:
        ranked = await llm_rerank(q or keyword, head, _rag_llm_fn())
    except Exception as e:
        print(f"[RAG-LITE] 重排降级为字面排序: {e}")
        ranked = head
    # LLM 未覆盖的候选（第 21 条起）按字面分接在后面，不丢失召回
    return (ranked + tail)[:max(1, min(int(limit or 30), 60))], False


# 计数口径唯一来源在 tool_evidence.chat_evidence_need。
# 机器人识别统一走 app.agent_core.bot_identity：从 DWS 群成员分桶 + 消息元数据
# 自动识别，不再在代码里写死 bot 名字。

# 统计类问题的日期偏移：slot/原文里出现「昨天」等措辞时必须按该日统计，
# 不能一律按「今天」。只识别明确措辞，识别不到就按今天（与旧行为一致）。
_DAY_OFFSET_RULES = (
    ("前天", -2), ("昨天", -1), ("昨日", -1), ("今天", 0), ("今日", 0),
    ("当天", 0), ("本周", 0), ("最近", 0),
)
_DAY_LABELS = {-2: "前天", -1: "昨天", 0: "今天"}


def _day_offset_from_text(text: str) -> int | None:
    """从文本里识别明确日期措辞，返回相对今天的偏移；识别不到返回 None。"""
    q = str(text or "")
    for word, offset in _DAY_OFFSET_RULES:
        if word in q:
            return offset
    return None


async def _tool_count_speakers(ctx: dict) -> str:
    """统计类问题专用：按自然日拉全量消息，直接给出计数结论，不经过关键词重排。

    统计日期必须消费 intent_decision.slots.time：此前硬编码「今天」，
    「昨天谁发言最多」被路由放行后会得到今天的统计（实测复现答错）。
    """
    cid = str(ctx.get("chat_id") or "")
    if not cid:
        return "无法获取当前群 ID，发言统计暂不可用"
    full_cid = await resolve_full_cid(cid)
    now = datetime.now().astimezone()
    today = now.date()
    decision = ctx.get("intent_decision") or {}
    slot_time = str((decision.get("slots") or {}).get("time") or "").strip()
    question = str(ctx.get("question") or "")
    # 以用户原文为准：向量路由层填的 slots.time 是硬编码「今天」，
    # 若优先用 slot，「昨天谁发言最多」会得到今天的统计。
    day_offset = _day_offset_from_text(question)
    if day_offset is None:
        day_offset = _day_offset_from_text(slot_time) or 0
    target = today + timedelta(days=day_offset)
    start = datetime.combine(target, datetime.min.time(), tzinfo=now.tzinfo)
    end = start + timedelta(days=1)
    data = await run_dws_json(
        ["chat", "+chat-messages", "--group", full_cid,
         "--start", start.isoformat(timespec="seconds"),
         "--end", end.isoformat(timespec="seconds"),
         "--no-reactions", "--page-all", "--max-items", "2000", "-f", "json"],
        timeout=60)
    if not isinstance(data, dict) or data.get("error"):
        return "群消息拉取失败（接口异常或权限不足），请稍后再试，不要猜人数或条数"
    msgs = data.get("messages") or []
    _, users, bots, _ = await _group_roster(full_cid)
    bot_names = bot_names_from_roster(bots, users)
    counts: dict[str, int] = {}
    for msg in msgs:
        if not isinstance(msg, dict):
            continue
        sender = str(_pick(msg, "senderName", "senderNick", "sender", "senderId") or "").strip()
        ts = str(_pick(msg, "createdAt", "createTime", "sendTime", "time") or "")[:10]
        if (not sender or is_bot_sender(sender, bot_names)
                or is_bot_message(msg) or ts != target.isoformat()):
            continue
        counts[sender] = counts.get(sender, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    total = sum(counts.values())
    human_names = [
        str(_pick(u, "name", "nick", "userName") or "").strip()
        for u in (users or [])
    ]
    silent = [n for n in human_names if n and not any(n in s or s in n for s in counts)]
    label = _DAY_LABELS.get(day_offset, target.isoformat())
    end_label = f"{now:%H:%M}" if day_offset == 0 else "24:00"
    lines = [f"【统计口径】{target.isoformat()}（{label}）00:00—{end_label}，"
             f"本群人类成员发言共 {total} 条；机器人消息已排除。"]
    if ranked:
        lines.append("【发言人计数】" + "、".join(f"{n} {c} 条" for n, c in ranked))
        top_name, top_count = ranked[0]
        lines.append(f"【发言最多】{top_name}（{top_count} 条）。")
    else:
        lines.append(f"【发言最多】{label}没有人类成员发言。")
    if silent:
        lines.append("【未发言成员】" + "、".join(silent))
    lines.append("请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。")
    return "\n".join(lines)


async def _tool_search_chat(args: dict, ctx: dict) -> str:
    """F8 群聊检索（RAG-lite：实时拉取 + 关键词/2-gram + LLM 重排，当次内存使用、不落盘）"""
    cid = str(ctx.get("chat_id") or "")
    if not cid:
        return "无法获取当前群 ID，群消息检索暂不可用"
    # 取证模式由 tool_evidence.chat_evidence_need 一处裁决：
    # 纯计数才走全量统计；总结/画像/按发言创作一律返回可引用原文。
    decision = ctx.get("intent_decision") or {}
    question = str(ctx.get("question") or "")
    need = chat_evidence_need(question, decision)
    if need.mode == "count":
        return await _tool_count_speakers(ctx)
    days = max(1, min(int(args.get("days") or (30 if need.mode == "transcript" else 7)), 30))
    kw = (args.get("keyword") or need.target or "").strip()
    tokens = _search_tokens(kw)
    if kw and not tokens:
        # 关键词全是泛词：交给 RAG-lite 用问题原文做 2-gram 与重排，避免把「谁没发言」判错
        kw = ""
    want_self = _asks_about_self(question)
    ranked, all_failed = await rag_lite_retrieve(
        query=kw or question, chat_id=cid, days=days, limit=40,
        keyword=kw, want_self=want_self,
        # 显式关键词才硬过滤；总结/画像类用全量近期消息交给重排
        strict=bool(kw) and need.mode != "transcript")
    if all_failed:
        return "群消息检索失败（接口异常或权限不足），请稍后再试"
    label = f"关键词「{kw}」近{days}天" if kw else "最近消息"
    if want_self:
        label += "（含小助手自己发过的消息）"
        print("[CHAT] 自召回：已纳入小助手自己的历史消息")
    if not ranked:
        return f"{label}没有查到相关消息（如实告诉用户：没有记录，不要编造）"
    counts: dict[str, int] = {}
    for r in ranked:
        counts[r.sender] = counts.get(r.sender, 0) + 1
    dist = "、".join(f"{k} {v} 条"
                     for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:12])
    # 相关性优先的前 30 条，再给未被覆盖的发言人补一条代表消息
    top = ranked[:30]
    covered = {r.sender for r in top}
    extra = []
    for r in ranked:
        if r.sender not in covered:
            extra.append(r)
            covered.add(r.sender)
        if len(extra) >= 10:
            break
    shown = top + extra
    out = [
        f"- 时间：{r.ts}｜发言人：{r.sender}｜原文：{r.text}"
        f"｜messageId：{r.mid or '无'}" + (f"｜链接：{r.link}" if r.link else "")
        for r in shown
    ]
    if need.mode == "transcript":
        guidance = ("本轮是基于群发言的内容型问题：必须依据下面的原文概括/创作，"
                    "不能只给条数；用户没逐条要原文时不要复述整段工具数据，"
                    "但要让答复能看出发言内容。")
    else:
        guidance = ("默认只给简洁结论，不要复述消息原文；"
                    "用户明确要原文/原话/逐条时才逐条引用。")
    return (f"{label}共 {len(ranked)} 条（发言人分布：{dist}）。"
            f"以下按相关性排序，含前 {len(top)} 条 + 其他发言人代表消息，共 {len(shown)} 条；"
            f"{guidance}画像/总结类问题必须覆盖分布里出现的发言人，"
            f"不能因为列表里没展示就说对方没发言：\n"
            + "\n".join(out))


async def _group_owner_name(chat_id: str) -> str:
    """取本群群主昵称（10 分钟缓存），用于把「群主」解析成真实联系人"""
    if not chat_id:
        return ""
    ck = ("group_owner", chat_id)
    cached = CACHE.get(ck)
    if cached is not None:
        return str(cached)
    full = await resolve_full_cid(chat_id)
    info = await run_dws_json(
        ["chat", "+conversation-info", "--group", full, "-f", "json"], timeout=30)
    ci = ((info or {}).get("result") or {}).get("conversationInfo") or {}
    owner = str(ci.get("ownerNick") or "").strip()
    if owner:
        CACHE.set(ck, owner, 600)
    return owner


async def _resolve_dm_name(name: str, ctx: dict) -> str:
    """把「群主」这类角色称呼解析成真实姓名；解析不到就原样返回"""
    n = str(name or "").strip()
    if not n:
        return n
    if _DM_ROLE_RE.match(n) or ("群主" in n and len(n) <= 8):
        owner = await _group_owner_name(str(ctx.get("chat_id") or ""))
        if owner:
            resolved = _name_query(owner)
            print(f"[TOOL] 私聊对象「{n}」按群主解析为「{resolved}」")
            return resolved
    return n


async def maybe_answer_group_owner(chat_id: str, question: str,
                                   slots: dict | None = None) -> str | None:
    """「群主是谁/叫什么」直接用群信息回答，避免意图层当成歧义反复澄清。
    命中由 LLM 意图决定：person_profile + target=群主 才执行，不再用正则猜。"""
    slots = slots or {}
    if str(slots.get("target") or slots.get("target_ref") or "").strip() != "群主":
        return None
    owner = await _group_owner_name(str(chat_id or ""))
    if not owner:
        return None
    return f"本群群主是 **{owner}**。"


async def _tool_list_group_members(args: dict, ctx: dict) -> str:
    """列出当前群信息与成员（人/机器人分桶），用于「这是什么群/群里有谁」"""
    cid = str(ctx.get("chat_id") or "")
    if not cid:
        return "无法获取当前群 ID，群成员查询暂不可用"
    full = await resolve_full_cid(cid)
    ci, users, bots, ok = await _group_roster(full)
    if not ok:
        return "群成员查询失败（接口异常或权限不足），请稍后再试"
    title = str(ci.get("title") or "本群")
    head = (f"本群「{title}」"
            + (f"，群主 {ci.get('ownerNick')}" if ci.get("ownerNick") else "")
            + f"，成员 {len(users)} 人"
            + (f"，机器人 {len(bots)} 个" if bots else "") + "：")
    lines = [head + ("\n" + "、".join(
        f"{u.get('name') or u.get('nick')}（{u.get('role')}）" if u.get("role") else
        str(u.get("name") or u.get("nick")) for u in users) if users else "（无人类成员）")]
    if bots:
        lines.append("机器人：" + "、".join(str(b.get("name") or "") for b in bots))
    return "\n".join(lines)


async def _tool_send_group_message(args: dict, ctx: dict) -> str:
    """往当前群主动发消息（文本/富文本/文件），用于把检索结果推送到群里"""
    cid = str(ctx.get("chat_id") or "")
    if not cid:
        return "无法获取当前群 ID，群消息发送暂不可用"
    text = str(args.get("text") or "").strip()
    md = str(args.get("markdown") or "").strip()
    path = str(args.get("file") or "").strip()
    if not (text or md or path):
        return "请提供要发送的内容（text / markdown / file 至少一个）"
    # 去掉消息里的 @机器人 mention，避免发出的内容被事件流再次识别为 @ 触发机器人
    text = MENTION_RE.sub(lambda m: m.group(0)[1:], text)
    md = MENTION_RE.sub(lambda m: m.group(0)[1:], md)
    full = await resolve_full_cid(cid)
    cmd = ["chat", "+messages-send", "--as", "user", "--group", full]
    if path:
        cmd += ["--msg-type", "file", "--file", path]
        label = f"文件 {path}"
    elif md:
        cmd += ["--markdown", md[:4000]]
        label = md[:60]
    else:
        cmd += ["--text", text[:2000]]
        label = text[:60]
    cmd += ["-f", "json"]
    dry = bool(args.get("dry_run"))
    cmd.append("--dry-run" if dry else "--yes")
    out = await run_dws(cmd, timeout=45)
    data = _parse_json_obj(out) or {}
    compact = out.replace(" ", "")
    planned = ('"failedCount":0' in compact
               and ('"actionCount":1' in compact or '"processQueryKey"' in compact
                    or '"messageId"' in compact))
    ok = (data.get("ok") is True or data.get("success") is True
          or bool(data.get("messageId")) or planned)
    if ok:
        if dry or data.get("dry_run") is True:
            return f"[DRY-RUN] 已确认可发送到当前群：{label}"
        return f"已发送到当前群：{label}"
    if '"errcode":0' in compact:
        return f"已发送到当前群：{label}"
    return f"群消息发送失败（{_dws_error_text(out, data) or '接口异常'}）"


def _msg_link(m: dict) -> str:
    """只采用消息数据里真实存在的 http 链接，没有就不输出，避免编造"""
    for key in ("messageLink", "msgLink", "jumpUrl", "link", "url"):
        v = str(_pick(m, key) or "").strip()
        if v.startswith("http"):
            return v
    return ""


def _fmt_msg_line(m: dict) -> str:
    """统一渲染一条群消息：时间｜发言人｜原文｜messageId（有真实链接时附加）"""
    ts = str(_pick(m, "createTime", "createdAt", "sendTime", "time") or "")[:19]
    snd = str(_pick(m, "sender", "senderName", "senderNick", "senderId") or "未知")
    txt = clean_text(str(_pick(m, "text", "content", "contentText", "body") or ""))[:300]
    mid = str(_pick(m, "messageId", "message_id", "id") or "")
    line = (f"- 时间：{ts or '未知'}｜发言人：{snd}｜原文：{txt}"
            f"｜messageId：{mid or '无'}")
    link = _msg_link(m)
    if link:
        line += f"｜链接：{link}"
    return line


async def _tool_read_message_thread(args: dict, ctx: dict) -> str:
    """按 message_id 精确读单条消息（含引用/话题回复），或按关键词取最近几条上下文"""
    mid = str(args.get("message_id") or "").strip()
    kw = str(args.get("keyword") or "").strip()
    try:
        limit = max(1, min(int(args.get("limit") or 5), 20))
    except (TypeError, ValueError):
        limit = 5
    if mid:
        data = await run_dws_json(
            ["chat", "+messages-mget", "--msg-ids", mid, "-f", "json"], timeout=45)
        if not data or data.get("error"):
            return f"消息读取失败（{_dws_error_text('', data) or '接口异常或权限不足'}）"
        msgs = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
        if not msgs:
            return "消息读取失败：没有找到这条消息（可能已撤回或无权限）"
        lines = []
        for m in msgs:
            lines.append(_fmt_msg_line(m))
            for key in ("quotedMessages", "quoted", "threadReplies", "replies"):
                for sub in m.get(key) or []:
                    if isinstance(sub, dict):
                        prefix = "  引用 → " if key.startswith("q") else "  回复 → "
                        lines.append(prefix + _fmt_msg_line(sub).lstrip("- "))
        return f"消息详情（{len(msgs)} 条）：\n" + "\n".join(lines)
    cid = str(ctx.get("chat_id") or "")
    if not cid:
        return "消息读取失败：无法获取当前群 ID"
    full = await resolve_full_cid(cid)
    tokens = _search_tokens(kw)
    # 与 search_chat 一致：多词关键词用最长实体词检索，本地任意词命中即可
    query_kw = max(tokens, key=len) if tokens else kw
    msgs, all_failed = await _fetch_chat_msgs(full, query_kw, 7)
    if all_failed:
        return "消息读取失败（接口异常或权限不足），请稍后再试"
    picked = []
    seen_mid = set()
    for m in msgs:
        if not isinstance(m, dict):
            continue
        mid_i = str(_pick(m, "messageId", "message_id", "id") or "")
        if mid_i and mid_i in seen_mid:  # 分页批次的重复消息去重
            continue
        if mid_i:
            seen_mid.add(mid_i)
        txt = str(_pick(m, "text", "content", "contentText", "body") or "")
        snd = str(_pick(m, "sender", "senderName", "senderNick", "senderId") or "")
        haystack = f"{snd} {txt}".lower()
        if tokens and not any(t.lower() in haystack for t in tokens):
            continue
        picked.append(m)
    if not picked:
        return f"消息读取失败：没有找到{'关键词「' + kw + '」相关的' if kw else '最近的'}消息"
    picked.sort(key=lambda m: str(_pick(m, "createTime", "createdAt", "sendTime", "time") or ""))
    picked = picked[-limit:]
    return (f"最近 {len(picked)} 条消息（含 messageId，可继续按 message_id 精确读取）：\n"
            + "\n".join(_fmt_msg_line(m) for m in picked))


_full_cid_list: list[str] = []  # 完整 openConversationId 列表（cid 中可能含 base64 的 "/"，禁止 split）
_cid_map_at = 0.0
CID_REFRESH = 600  # 群列表缓存秒数
CID_RETRY = 30     # 拉取失败后的重试秒数


async def resolve_full_cid(cid: str) -> str:
    """事件流的 conversation_id 可能是缩略尾部（如 cidExample2==）；
    A2UI 卡片/群消息接口必须完整 openConversationId（cid 开头），按群列表后缀匹配补全"""
    cid = (cid or "").strip()
    if not cid:
        return ""
    if cid.startswith("cid"):
        return cid
    global _cid_map_at
    if not _full_cid_list or time.time() - _cid_map_at > CID_REFRESH:
        data = await run_dws_json(["chat", "+my-groups", "--format", "json"], timeout=20)
        ids = [
            str(g.get("conversationId") or "")
            for g in ((data or {}).get("groups") or [])
            if isinstance(g, dict) and g.get("conversationId")
        ]
        if ids:
            _full_cid_list[:] = ids
            _cid_map_at = time.time()
        else:
            # 拉取失败：不要盲等 10 分钟，30 秒后允许重试
            _cid_map_at = time.time() - CID_REFRESH + CID_RETRY
            print("[WARN] 群列表拉取失败，稍后重试")
    for full in _full_cid_list:
        if same_group(full, cid):
            return full
    return cid


def build_clarify_card(surface_id: str, question: str, options: list[str]) -> str:
    """构造 A2UI 澄清卡片：question_id 放进每个按钮 event.context，回调原样带回"""
    components = [
        {"id": "root", "component": "Column",
         "children": ["q_title", "q_hint"] + [f"btn{i}" for i in range(len(options))]},
        {"id": "q_title", "component": "Text", "text": question},
        {"id": "q_hint", "component": "Text", "text": "点选后我会继续处理～"},
    ]
    for i, opt in enumerate(options):
        components.append({"id": f"btn{i}", "component": "Button",
                           "action": {"event": {"name": "clarify_choice",
                                                "context": {"option_index": str(i),
                                                            "option_text": opt}}},
                           "child": f"btn{i}_t"})
        components.append({"id": f"btn{i}_t", "component": "Text", "text": opt})
    msgs = [
        {"version": "v1.0", "createSurface": {"surfaceId": surface_id,
                                              "catalogId": "https://dingtalk.com/card/a2ui/catalogs/public/catalog.json"}},
        {"version": "v1.0", "updateDataModel": {"surfaceId": surface_id, "path": "/", "value": {}}},
        {"version": "v1.0", "updateComponents": {"surfaceId": surface_id, "components": components}},
    ]
    # dws --a2ui-messages 要求 JSON 字符串数组：每个元素是一条序列化消息
    return json.dumps([json.dumps(m, ensure_ascii=False, separators=(",", ":")) for m in msgs],
                      ensure_ascii=False, separators=(",", ":"))


async def send_clarify_card(chat_id: str, question: str, options: list[str]) -> str:
    """发送 A2UI 澄清卡片到群（user 身份），返回 bizId；失败返回空串"""
    full = await resolve_full_cid(chat_id)
    surface = f"clarify-{int(time.time() * 1000)}"
    payload = build_clarify_card(surface, question, options)
    raw = await run_dws(["chat", "+messages-send", "--as", "user", "--group", full,
                         "--a2ui-messages", payload, "--card-summary", question,
                         "--yes", "--format", "json"], timeout=30)
    try:
        d = json.loads(raw.strip())
        if d.get("ok"):
            biz = ((d.get("result") or {}).get("result") or {}).get("bizId") or ""
            if biz:
                print(f"[CLARIFY] 卡片已发送 bizId={biz[:48]}")
                return biz
    except (json.JSONDecodeError, AttributeError):
        pass
    print(f"[CLARIFY] 卡片发送失败: {raw[:150]}")
    return ""


def _card_actor_ok(operator: str, asker: str) -> bool:
    """卡片点选身份校验：身份缺失或两侧 ID 空间不同（uid vs openDingTalkId）时放行并记录"""
    operator, asker = str(operator or "").strip(), str(asker or "").strip()
    if not operator or not asker:
        return True
    if operator == asker:
        return True
    return operator.isdigit() != asker.isdigit()


def _card_option_from_ctx(ctx: dict, options: list[str]) -> str:
    """从回调上下文里取出用户选中的选项文本（兼容按钮 action 与 questions/answers 两种形态）"""
    if not isinstance(ctx, dict):
        return ""
    idx = ctx.get("option_index")
    if idx is not None:
        try:
            i = int(idx)
            if 0 <= i < len(options):
                return options[i]
        except (TypeError, ValueError):
            pass
    for k in ("option_text", "label", "text", "value"):
        v = ctx.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    answers, questions = ctx.get("answers"), ctx.get("questions")
    if isinstance(answers, str):
        try:
            answers = json.loads(answers)
        except json.JSONDecodeError:
            answers = {}
    if isinstance(questions, str):
        try:
            questions = json.loads(questions)
        except json.JSONDecodeError:
            questions = []
    if isinstance(answers, dict) and isinstance(questions, list) and questions:
        q = questions[0] if isinstance(questions[0], dict) else {}
        ans = answers.get(str(q.get("id"))) or {}
        sel = ans.get("selected") or []
        if sel:
            labels = {str(o.get("id")): str(o.get("label")) for o in (q.get("options") or [])
                      if isinstance(o, dict)}
            return labels.get(str(sel[0]), str(sel[0]))
        if ans.get("custom"):
            return str(ans["custom"])
    for k in ("context", "actionValue", "params", "data"):  # 兼容多包一层的情况
        sub = ctx.get(k)
        if isinstance(sub, dict):
            got = _card_option_from_ctx(sub, options)
            if got:
                return got
    return ""


# ==================== 图片理解 + 视频生成（M2c+ 增强能力） ====================
# 图片理解：dws download-media 下载 @ 消息里的图片 -> agnes-3.0-flash vision 描述（实测支持）
IMG_MEDIA_RE = re.compile(r"\[[^\]]*图片[^\]]*\]\(mediaId=([^)]+)\)")


# ---------- 输入清洗（PRD §5.4，纯函数，进 LLM 前强制执行） ----------
CLI_HINT_RE = re.compile(r"注意：如需下载[^\n]*")  # dws 注入的提示文本
# 媒体占位符有多种形态：`[图片消息](mediaId=...)`、`[图片](mediaId=...)`、
# `[文件](mediaId=...)`、裸的 `[图片]`。旧正则只认方括号里带「消息」的写法，
# 于是 `[图片](mediaId=xxx)` 不会被归一：mediaId 原样进入模型被当正文复述，
# 纯图片消息也会被当成「有文字问题」而不走视觉理解。
MEDIA_TOKEN_RE = re.compile(
    r"\[媒体\]"                                  # 已归一形态，必须保持可识别（幂等）
    r"|\[[^\]]*\]\([^)]*mediaId[^)]*\)"          # 任意带 mediaId 的占位链接
    r"|\[[^\]]*(?:图片|文件|附件|语音|视频)[^\]]*\](?!\()"  # 无 mediaId 的媒体占位符
    #                                                       （`[文件](https://…)` 是正常链接，不动）
    r"|\[[^\]]*消息\]\([^)]*\)",                # 历史形态兼容
    re.I,
)
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # 控制字符


def clean_text(text: str) -> str:
    """清洗事件文本：剥 CLI 提示、媒体占位符归一、控制字符、超长截断、空白归一"""
    s = CLI_HINT_RE.sub("", text or "")
    s = MEDIA_TOKEN_RE.sub("[媒体]", s)
    s = CTRL_RE.sub("", s)
    s = re.sub(r"[ \t\u3000]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    s = s.strip()
    if len(s) > INPUT_MAX_LEN:
        s = s[:INPUT_MAX_LEN] + "…（超长已截断）"
    return s


def extract_question(content: str) -> str | None:
    """取 @机器人 之外的全部清洗文字作为问题（@ 在句首/句中/句尾均可）。
    返回 None=与机器人无关；返回 ""=@ 了但只有媒体（需引导话术）；其余=有效问题"""
    if not content or MENTION not in content:
        return None
    q = clean_text(MENTION_RE.sub(" ", content))
    if q.replace("[媒体]", "").strip() == "":
        q = ""
    return q


async def _group_roster(full: str) -> tuple[dict, list[dict], list[dict], bool]:
    """群信息 + 成员（人/机器人分桶）：返回 (群信息, 人类成员, 机器人, 是否成功)"""
    info = await run_dws_json(
        ["chat", "+conversation-info", "--group", full, "-f", "json"], timeout=30)
    ci = ((info or {}).get("result") or {}).get("conversationInfo") or {}
    mem = await run_dws_json(
        ["chat", "+chat-members-list", "--group", full, "-f", "json"], timeout=45)
    if not mem or mem.get("error"):
        return ci if isinstance(ci, dict) else {}, [], [], False
    users = [u for u in (mem.get("users") or []) if isinstance(u, dict)]
    bots = [b for b in (mem.get("bots") or []) if isinstance(b, dict)]
    return (ci if isinstance(ci, dict) else {}), users, bots, True


async def _day_messages(full: str, day: str) -> tuple[list[dict], bool]:
    """按范围模式取某一天的全部群消息（asc + page-all），返回 (消息, 是否取全)"""
    from datetime import datetime, timedelta
    start = f"{day}T00:00:00+08:00"
    try:
        end = (datetime.fromisoformat(start) + timedelta(days=1)).isoformat()
    except ValueError:
        return [], False
    data = await run_dws_json(
        ["chat", "+chat-messages", "--group", full, "--start", start, "--end", end,
         "--order", "asc", "--page-all", "--max-items", "2000", "-f", "json"], timeout=90)
    if not data or data.get("error"):
        return [], False
    msgs = data.get("messages") or (data.get("data") or {}).get("messages") or []
    complete = data.get("complete")
    if complete is None:
        complete = not data.get("hasMore")
    return [m for m in msgs if isinstance(m, dict)], bool(complete)


def _is_single_topic(question: str) -> bool:
    """是否单一问题：多诉求（还有/另外/以及…）交给复合指令与规划器，避免被单点处理器截胡"""
    q = question or ""
    if re.search(r"(另外|以及|还有|同时|顺便|并且|；|;)", q):
        return False
    return len(re.findall(r"[，,]", q)) <= 1


def _is_redpacket_msg(m: dict) -> bool:
    """红包判定：只认以「[红包]/【红包】」开头的卡片消息，避免正文里提到红包的聊天被误统计"""
    text = str(_pick(m, "text", "content", "contentText", "body") or "").strip()
    mt = str(_pick(m, "msgType", "msgtype", "type") or "").lower()
    return text.startswith("[红包]") or text.startswith("【红包】") or mt in ("hongbao", "redpacket")


def _quoted_context(evt: dict) -> str:
    """取出「引用/回复」的原消息正文，拼到当前提问前，便于理解「这些/上面那条」"""
    qm = evt.get("quoted_message")
    qtext, qsnd = "", ""
    if isinstance(qm, dict):
        qtext = clean_text(_pick(qm, "content", "text") or "")
        qsnd = str(qm.get("sender") or "").strip()
    elif isinstance(qm, str):
        qtext = clean_text(qm)
    qtext = qtext.replace("[媒体]", "").strip()
    if not qtext:
        return ""
    # 压成一行：引用块固定占 problem 的首行，agent_intent.strip_quoted 才能可靠剥离
    # （引用原文里本来就有换行时，多行引用会被误当成用户本轮的多条诉求）。
    qtext = re.sub(r"\s*\n+\s*", " ", qtext)
    return f"[引用{'@' + qsnd if qsnd else '消息'}] {qtext[:1500]}"


def with_quoted_context(question: str, evt: dict) -> str:
    """把被引用原文前置到本轮提问前（群聊 InboundGateway 与私聊入口共用的唯一入口）。

    群聊此前在网关里拼、私聊干脆不拼，导致同一个「引用」在两条入口上行为不一致；
    拼接规则只保留这一处。没有引用、或本轮没有正文时原样返回。
    """
    qctx = _quoted_context(evt)
    q = str(question or "").strip()
    if not qctx or not q:
        return q
    return f"{qctx}\n{q}"
