# -*- coding: utf-8 -*-
"""
钉钉自定义机器人 AI 问答（Outgoing 回调模式）
群里 @机器人 -> 钉钉 POST 到本服务 -> 调用 Agnes 3.0 Flash -> 通过 sessionWebhook 回复到群里

前置条件：
1. 自定义机器人在编辑界面开启「Outgoing 机制」，回调地址填 https://<公网地址>/bot
2. 本地服务通过内网穿透暴露到公网（cpolar / ngrok / frp 等）
"""
import asyncio
import base64
import hashlib
import hmac
from collections import OrderedDict
import json
import os
import re
import time

import aiohttp
from aiohttp import web
from dotenv import load_dotenv
from app.integrations import model_gateway

# override=True：.env 优先于系统环境变量（避免系统中残留的旧 Key 干扰）
load_dotenv(override=True)

AGNES_API_KEY = model_gateway.api_key()   # 对话模型密钥：LLM_API_KEY（智谱 GLM）
# Outgoing 回调使用机器人签名密钥，应用机器人使用对应 appSecret。
CALLBACK_SECRET = os.getenv("DINGTALK_CALLBACK_SECRET", "").strip()
FALLBACK_WEBHOOK = os.getenv("FALLBACK_WEBHOOK", "").strip()
# 机器人创建时设置的安全关键词，回复内容会带上它以通过校验（留空则不处理）
REPLY_KEYWORD = os.getenv("REPLY_KEYWORD", "").strip()
PORT = int(os.getenv("PORT", "8000"))
# 单聊问答是否同时同步到群（默认开）；群 webhook 可单独指定
# 单聊问答是否同步到群：默认关闭。
# 管理员私聊入口会承载请假等隐私操作（假期类型/时间/事由/代理人），
# 同步到群等于把私聊内容广播出去，所以默认必须是关的；
# 确实需要公开同步时再显式设 DM_MIRROR_TO_GROUP=1。
DM_MIRROR_TO_GROUP = os.getenv("DM_MIRROR_TO_GROUP", "0") != "0"
DM_MIRROR_WEBHOOK = os.getenv("DM_MIRROR_WEBHOOK", FALLBACK_WEBHOOK)
# 默认只同步管理员/所有者本人的单聊；普通成员的单聊涉及隐私，不同步到群
DM_MIRROR_MEMBERS = os.getenv("DM_MIRROR_MEMBERS", "0") == "1"
# Outgoing 回调是否也处理群消息（默认关：群消息由 reply_bot 处理，避免重复回复）
BOT_HANDLE_GROUP = os.getenv("BOT_HANDLE_GROUP", "0") == "1"

AGNES_MODEL = model_gateway.primary_model()

SYSTEM_PROMPT = (
    "你是钉钉群里的 AI 助手，请用简洁、准确的中文回答群成员的问题。"
    "回答控制在 500 字以内，适合在群聊中直接阅读，避免冗长。"
)

# 会话记忆：每个群保留最近多轮上下文
MAX_HISTORY = 10
_conversations: dict[str, list[dict]] = {}

ai_client = model_gateway.ModelClient()

# 已处理消息去重（钉钉超时会重试，避免重复回复）
processed_msg_ids: OrderedDict[str, None] = OrderedDict()
# 2026-12-08 修复：回调任务持强引用、按会话串行、失败回滚去重标记。
# 原因：旧代码用裸 create_task，后台任务被 GC/异常静默丢失；失败后 msgId
# 仍留在去重表，钉钉重试会被吞掉；同会话并发还会让聊天历史顺序交错。
_TASK_REFS: set[asyncio.Task] = set()
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}
_CALLBACK_SEMAPHORE = asyncio.Semaphore(8)


def _session_lock(key: str) -> asyncio.Lock:
    lock = _SESSION_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _SESSION_LOCKS[key] = lock
    return lock


async def _run_callback_task(msg_id: str, payload: dict, key: str) -> None:
    try:
        async with _CALLBACK_SEMAPHORE, _session_lock(key):
            await process_message(payload)
        processed_msg_ids[msg_id] = time.time()
    except Exception:
        processed_msg_ids.pop(msg_id, None)
        raise


def _callback_done(task: asyncio.Task) -> None:
    _TASK_REFS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        print(f"[ERROR] 回调任务失败: {task.exception()}")


async def ask_agnes(conversation_id: str, question: str) -> str:
    history = _conversations.setdefault(conversation_id, [])
    history.append({"role": "user", "content": question})

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history[-MAX_HISTORY:]
    from app.integrations.model_gateway import purpose_scope
    with purpose_scope("ask_agnes"):
        resp = await ai_client.chat.completions.create(
            model=AGNES_MODEL,
            messages=messages,
            max_tokens=2048,
            temperature=0.7,
        )
    answer = resp.choices[0].message.content or "（AI 未返回内容，请重试）"

    history.append({"role": "assistant", "content": answer})
    if len(history) > MAX_HISTORY:
        del history[:-MAX_HISTORY]
    return answer


async def send_reply(session: aiohttp.ClientSession, webhook: str, text: str) -> bool:
    """通过 webhook 发送 markdown 消息到群（自动带上安全关键词）"""
    if not webhook:
        return False
    title = "AI 回复"
    if REPLY_KEYWORD:
        title = f"{REPLY_KEYWORD} AI 回复"
        text = f"{text}\n\n{REPLY_KEYWORD}"
    body = {
        "msgtype": "markdown",
        "markdown": {"title": title, "text": text},
    }
    try:
        async with session.post(webhook, json=body, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            result = await resp.json()
            ok = resp.status == 200 and result.get("errcode") == 0
            if not ok:
                print(f"[WARN] webhook 回复失败: {result}")
            return ok
    except Exception as e:
        print(f"[ERROR] webhook 请求异常: {e}")
        return False


async def _answer_dm(question: str, sender: str, sender_id: str, chat_id: str) -> str:
    """单聊问答：优先复用 reply_bot 的规划+工具链（能查通讯录/文档/日程等），失败回退普通问答"""
    try:
        from app.runtime import reply_bot as rb
        from app.agent_core.intent_layer import resolve_intent_decision
        if rb.requested_build_branches(question):
            if not rb.is_admin(sender_id, sender):
                return "构建需要管理员权限。"
            return await rb._tool_trigger_build({}, {"question": question})
        admin = rb.is_admin(sender_id, sender)
        intent = await rb.classify_intent_llm(
            question, sender, sender_id,
            context=rb._recent_context(chat_id, sender),
            is_admin_user=admin)
        decision = resolve_intent_decision(question, intent, {"chat_id": chat_id})
        if decision.intent != decision.raw_intent or decision.conflicts:
            print(f"[DM][INTENT-LAYER] {decision.as_log_dict()}")
        if decision.intent != decision.raw_intent or decision.route == "legacy":
            intent = decision.apply_to(intent)
        print(f"[DM][INTENT] source={intent.get('source')} intent={intent['intent']} "
              f"conf={intent['confidence']} goal={intent.get('goal', '')} "
              f"shape={intent.get('answer_shape')} slots={intent['slots']}")
        if decision.need_clarify:
            clarify = decision.clarify_question or str(intent.get("clarify_question") or "")
            if clarify:
                return clarify
        _, answer = await rb.dispatch_intent(intent, chat_id, sender, question, sender_id)
        if answer:
            answer = await rb.ensure_answer_complete(
                chat_id, sender, question, answer, intent, sender_id)
            return answer
        intent_hint = ""
        if intent.get("goal"):
            intent_hint = f"{intent['goal']}；期望输出形态：{intent.get('answer_shape', 'text')}"
        answer, _ = await rb.answer_with_tools(
            chat_id, sender, question, sender_id,
            deadline=time.monotonic() + 130, intent_hint=intent_hint)
        answer = await rb.ensure_answer_complete(
            chat_id, sender, question, answer or "", intent, sender_id)
        return answer or "（AI 未返回内容，请重试）"
    except Exception as e:
        print(f"[WARN] 单聊工具链不可用，回退普通回答: {e}")
        text = await ask_agnes(chat_id, question)
        return text


async def process_message(payload: dict):
    """异步处理：调 AI 并回复（先返回 200，避免钉钉超时重试）"""
    conversation_id = payload.get("conversationId", "default")
    sender_nick = payload.get("senderNick", "有人")
    sender_id = str(payload.get("senderStaffId") or payload.get("senderId") or "")
    session_webhook = payload.get("sessionWebhook", "")
    conv_type = str(payload.get("conversationType") or "")

    text_obj = payload.get("text") or {}
    question = (text_obj.get("content") or "").strip()
    question = re.sub(r"@\S+\s*", "", question).strip()  # 单聊里 @机器人 只是称呼，去掉不影响语义

    is_dm = conv_type == "1"
    if not is_dm and not BOT_HANDLE_GROUP:
        # 群消息由常驻的 reply_bot 处理；这里默认忽略，避免同一问题被回复两次
        print(f"[SKIP] 群消息交给 reply_bot: {conversation_id[-12:]}")
        return

    async with aiohttp.ClientSession() as session:
        if not question:
            await send_reply(session, session_webhook, "请直接输入文字问题，我就能回答啦~")
            return

        try:
            answer = await asyncio.wait_for(
                _answer_dm(question, sender_nick, sender_id, conversation_id), timeout=150)
        except Exception as e:
            print(f"[ERROR] 单聊问答失败: {e}")
            answer = None

        if not answer:
            await send_reply(session, session_webhook, "AI 服务暂时不可用，请稍后再试。")
            return

        if len(answer) > 3500:
            answer = answer[:3500] + "\n\n...（内容过长已截断）"

        # 对外称呼：统一使用本人原名/群昵称，不再替换成「主人」代称
        rb = None
        display_sender = sender_nick
        try:
            from app.runtime import reply_bot as rb
            display_sender = rb.display_name(sender_nick, sender_id)
        except Exception as e:
            print(f"[WARN] 称呼处理降级: {e}")

        # 1) 回复单聊
        reply_text = answer if is_dm else f"**{display_sender}** 提问：{question}\n\n---\n\n{answer}"
        ok = await send_reply(session, session_webhook, reply_text) if session_webhook else False
        if not ok and not is_dm:
            await send_reply(session, FALLBACK_WEBHOOK, reply_text)

        # 2) 单聊问答同步到群：默认仅管理员/所有者本人，避免普通成员隐私外泄
        if is_dm and DM_MIRROR_TO_GROUP:
            mirror_ok = DM_MIRROR_MEMBERS
            if not mirror_ok:
                try:
                    mirror_ok = bool(rb and rb.is_admin(sender_id, sender_nick))
                except Exception as e:
                    print(f"[WARN] 权限判断失败，默认不同步: {e}")
                    mirror_ok = False
            if mirror_ok:
                mirror = (f"💬 **单聊问答同步**\n"
                          f"- 提问人：{display_sender}\n"
                          f"- 问题：{question}\n\n"
                          f"🤖 **回答**\n{answer}")
                sent = await send_reply(session, DM_MIRROR_WEBHOOK, mirror)
                print(f"[DM->GROUP] {sender_nick}: {'成功' if sent else '失败'}")
            else:
                print(f"[DM->GROUP] 跳过 {sender_nick}：非管理员，隐私保护不群发")
        if is_dm:
            print(f"[DM] {sender_nick}: {question[:40]} -> 已回复")


async def handle_callback(request: web.Request) -> web.Response:
    stamp = request.headers.get("timestamp", "")
    signature = request.headers.get("sign", "")
    if not CALLBACK_SECRET:
        return web.json_response({"ok": False}, status=503)
    if not re.fullmatch(r"[0-9]{13}", stamp) or abs(time.time() * 1000 - int(stamp)) > 3600000:
        return web.json_response({"ok": False}, status=401)
    digest = hmac.digest(CALLBACK_SECRET.encode(), f"{stamp}\n{CALLBACK_SECRET}".encode(), hashlib.sha256)
    if not hmac.compare_digest(base64.b64encode(digest), signature.encode()):
        return web.json_response({"ok": False}, status=401)
    try:
        payload = json.loads((await request.read()).decode("utf-8-sig"))
    except (ValueError, UnicodeError):
        return web.json_response({"ok": False}, status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("msgId"), str) or not payload["msgId"]:
        return web.json_response({"ok": False}, status=400)
    msg_id = payload["msgId"]

    # 去重：处理中先占位，失败时由 _run_callback_task 回滚，允许钉钉重试
    if msg_id in processed_msg_ids:
        return web.json_response({"ok": True})
    processed_msg_ids[msg_id] = None
    if len(processed_msg_ids) > 1000:
        processed_msg_ids.popitem(last=False)

    # 立即返回 200，异步处理消息（强引用 + 并发上限 + 同会话串行）
    key = str(payload.get("conversationId") or payload.get("senderStaffId") or "default")
    task = asyncio.create_task(_run_callback_task(msg_id, payload, key))
    _TASK_REFS.add(task)
    task.add_done_callback(_callback_done)
    return web.json_response({"ok": True})


async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "msg": "dingtalk-ai-bot running"})


def main():
    if not AGNES_API_KEY:
        raise SystemExit("请先在 .env 中填写 LLM_API_KEY（智谱 GLM-4.7-Flash）")

    app = web.Application()
    app.router.add_post("/bot", handle_callback)
    app.router.add_get("/", health)
    print(f"回调服务已启动: http://0.0.0.0:{PORT}/bot")
    print(f"请用内网穿透工具（如 cpolar: cpolar http {PORT}）获取公网地址，")
    print("并把 https://<公网地址>/bot 填到自定义机器人的 Outgoing 回调地址里")
    web.run_app(app, port=PORT)


if __name__ == "__main__":
    main()
