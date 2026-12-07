import aiohttp
import asyncio
import base64 as b64lib
import contextvars
import hashlib
import hmac
import re
import time
import urllib.parse
from dataclasses import dataclass

from dws_client import (
    mask_sensitive,
    same_group,
)
from group_config import GROUP_CONFIGS, GroupConfig


@dataclass(frozen=True)
class GroupDelivery:
    """单个群的 webhook 投递参数。"""
    webhook: str
    keyword: str
    secret: str


_DEFAULT_CONFIG = GROUP_CONFIGS[0] if GROUP_CONFIGS else GroupConfig("", "", "", "", "", "")
# 保留全局变量供旧调用/测试打桩：默认群来自 groups.json（或兼容 .env）
ROBOT_WEBHOOK = _DEFAULT_CONFIG.webhook
REPLY_KEYWORD = _DEFAULT_CONFIG.keyword
ROBOT_SECRET = _DEFAULT_CONFIG.secret

EXTRA_GROUP_DELIVERIES: dict[str, GroupDelivery] = {
    cfg.chat_id: GroupDelivery(cfg.webhook, cfg.keyword, cfg.secret)
    for cfg in GROUP_CONFIGS[1:] if cfg.chat_id and cfg.webhook
}


def _group_delivery(chat_id: str = "") -> GroupDelivery:
    """按群选择 webhook；未匹配到扩展群时回退到默认（第一群）配置。"""
    cid = (chat_id or "").strip()
    if cid:
        cfg = EXTRA_GROUP_DELIVERIES.get(cid)
        if cfg:
            return cfg
        for group_id, cfg in EXTRA_GROUP_DELIVERIES.items():
            if same_group(cid, group_id):
                return cfg
    # 默认配置动态读取全局变量，兼容运行时打桩/热更新
    return GroupDelivery(ROBOT_WEBHOOK, REPLY_KEYWORD, ROBOT_SECRET)


def _active_webhook(chat_id: str = "") -> str:
    return _group_delivery(chat_id).webhook


def _signed_webhook(chat_id: str = "") -> str:
    """机器人开启「加签」时生成带 timestamp/sign 的 webhook 地址"""
    cfg = _group_delivery(chat_id)
    if not cfg.secret:
        return cfg.webhook
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{cfg.secret}"
    digest = hmac.new(cfg.secret.encode("utf-8"), string_to_sign.encode("utf-8"),
                      hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(b64lib.b64encode(digest))
    return f"{cfg.webhook}&timestamp={ts}&sign={sign}"


PERMANENT_ERRCODES = {310000, 400101, 400403, 400404}  # 关键词/权限/参数类错误，重试无意义
# 钉钉 errcode=-1「系统繁忙」可能是请求已受理但响应丢失；重试会造成群里重复消息。
AMBIGUOUS_ERRCODES = {-1}
SEND_DEDUPE_WINDOW = 15  # 同一内容 15 秒内不重复投递
SEND_MAX_ATTEMPTS = 2  # webhook 失败重试次数（含首次）；过多重试会阻塞同群队列
SEND_RETRY_SLEEP = 1  # 重试间隔（秒）
_recent_sends: dict[str, float] = {}
# 去重必须限定在「同一次请求」内：不同人先后问出相同问题、得到相同答案时，
# 若只按内容去重会把后一条吞掉。作用域由请求入口绑定 trace_id，天然互不干扰。
_SEND_SCOPE: contextvars.ContextVar[str] = contextvars.ContextVar("send_scope", default="")
# 每个作用域（=一次请求）已成功发出的消息数。
# 用途：整体看门狗超时后，若该请求已经发出过回复，就不能再发兜底话术，
# 否则群里会出现「正常回答 + 超时提示」两条消息。
_SCOPE_SENT: dict[str, int] = {}
_SCOPE_SENT_MAX = 500


def bind_send_scope(scope: str) -> object:
    """绑定当前请求的消息去重作用域，返回用于复位的 token。"""
    return _SEND_SCOPE.set(str(scope or ""))


def reset_send_scope(token: object) -> None:
    """请求结束时复位作用域，避免污染同一 worker 的后续请求。"""
    _SEND_SCOPE.reset(token)


def scope_has_sent(scope: str) -> bool:
    """该请求作用域是否已成功发出过消息。"""
    return _SCOPE_SENT.get(str(scope or ""), 0) > 0


def forget_scope(scope: str) -> None:
    """请求结束后清理计数，避免无界增长。"""
    _SCOPE_SENT.pop(str(scope or ""), None)


MAX_CHUNK_CHARS = 6000  # 钉钉 markdown 单条别太长；按行切分，避免把表格行切断


def _split_text(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    text = str(text or "")
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > max_chars and current:
            chunks.append(current.rstrip("\n"))
            current = ""
        while len(line) > max_chars:
            chunks.append(line[:max_chars])
            line = line[max_chars:]
        current += line
    if current.strip():
        chunks.append(current.rstrip("\n"))
    return chunks


async def _post_chunk(text: str, dedupe_key: str, chat_id: str = "") -> bool:
    now = time.time()
    if len(_recent_sends) > 200:
        for k, ts in list(_recent_sends.items()):
            if now - ts > SEND_DEDUPE_WINDOW:
                _recent_sends.pop(k, None)
    if now - _recent_sends.get(dedupe_key, 0) < SEND_DEDUPE_WINDOW:
        print("[DEDUPE] 相同内容短时间内已投递，跳过重复发送")
        return True
    body = {
        "msgtype": "markdown",
        "markdown": {"title": f"{_group_delivery(chat_id).keyword} AI回复", "text": text},
    }
    for attempt in range(SEND_MAX_ATTEMPTS):
        try:
            async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=15)) as session, \
                    session.post(_signed_webhook(chat_id), json=body) as resp:
                result = await resp.json(content_type=None)
                if resp.status == 200 and result.get("errcode") == 0:
                    _recent_sends[dedupe_key] = time.time()
                    return True
                print(f"[WARN] webhook 第{attempt + 1}次失败: {result}")
                code = result.get("errcode")
                if code in AMBIGUOUS_ERRCODES:
                    # 可能已送达：记录为已投递并不重试，避免群里出现两份相同消息
                    print("[DEDUPE] 系统繁忙响应可能已送达，不重试")
                    _recent_sends[dedupe_key] = time.time()
                    return True
                if code in PERMANENT_ERRCODES:
                    break
        except Exception as e:
            print(f"[WARN] webhook 第{attempt + 1}次异常: {e}")
        if attempt < SEND_MAX_ATTEMPTS - 1:
            await asyncio.sleep(SEND_RETRY_SLEEP)
    return False


_EVIDENCE_MARK_RE = re.compile(r"\s*\[E\d+\]")
_TOOL_CALL_BLOCK_RE = re.compile(r"<tool_call>.*?</tool_call>", re.S | re.I)

# 提示词泄露后处理：这些是本系统 system prompt 的内部 XML 分区标签，
# 正常群聊几乎不会出现。一旦泄漏到群里说明模型在复述提示词，截掉该段。
_PROMPT_LEAK_RE = re.compile(
    r"</?(role|context|security|capabilities|behavior|output_format|tools|examples|"
    r"constraints|permissions|evidence_contract|slots|resolved_intent|expertise|"
    r"untrusted_content_policy|document_content|quotes|answers|summary)\b[^>]*>",
    re.I)
_LEAK_FALLBACK = "（回复生成异常，请重新提问）"


def strip_evidence_marks(text: str) -> str:
    """出站时去掉模型为证据校验而输出的 [E1]/[E2] 标记，用户可见回复不带编号。"""
    return _EVIDENCE_MARK_RE.sub("", str(text or ""))


def sanitize_outbound(text: str) -> str:
    """出站前清理不应出现在群聊里的模型内部标记。

    包括 `<tool_call>...` 块和未被解析器识别的 `[TOOL]` 尾段；
    这类内容一旦漏到群里会变成“机器人发了一段代码/工具调用”，
    进而触发其他机器人接话，形成机器人互聊。
    """
    cleaned = _TOOL_CALL_BLOCK_RE.sub("", str(text or ""))
    cleaned = re.split(r"\[TOOL\]", cleaned, maxsplit=1)[0]
    if _PROMPT_LEAK_RE.search(cleaned):
        # 只保留泄露标记之前的正常回答；整条都被污染时用固定兜底。
        cleaned = _PROMPT_LEAK_RE.split(cleaned, maxsplit=1)[0].strip()
        if not cleaned:
            cleaned = _LEAK_FALLBACK
        print("[LEAK] 已拦截疑似提示词泄露片段")
    return cleaned.strip()


async def send_reply(chat_id: str, text: str) -> bool:
    """通过对应群的机器人 webhook 发送回复；长内容按行分片发送，不再截断。"""
    webhook = _active_webhook(chat_id)
    if not webhook or "access_token=" not in webhook:
        print("[ERROR] 群未配置机器人 webhook（ROBOT_ACCESS_TOKEN）")
        return False
    text = sanitize_outbound(strip_evidence_marks(mask_sensitive(text or "")))
    if not text.strip():
        text = "（空回复）"
    chunks = _split_text(text)
    results = []
    for idx, chunk in enumerate(chunks):
        if idx:
            chunk = f"（续）\n{chunk}"
        key = f"{chat_id}|{_SEND_SCOPE.get()}|{hashlib.sha256(chunk.encode('utf-8')).hexdigest()}"
        results.append(await _post_chunk(chunk, key, chat_id))
    ok = all(results)
    # 只要有任意一片发成功，就视为「本请求已投递」：否则长回复中某一后段失败时，
    # 看门狗会误判为没发过、再补一条兜底，群里出现「正常回答 + 超时提示」两条。
    if any(results):
        scope = _SEND_SCOPE.get()
        if scope:
            _SCOPE_SENT[scope] = _SCOPE_SENT.get(scope, 0) + 1
            while len(_SCOPE_SENT) > _SCOPE_SENT_MAX:
                _SCOPE_SENT.pop(next(iter(_SCOPE_SENT)), None)
    return ok


async def send_action_card(
    title: str, markdown_text: str, btn_text: str = "知道了", chat_id: str = "",
) -> bool:
    """webhook 原生卡片消息（actionCard）：比纯 markdown 美观，带一个按钮"""
    webhook = _active_webhook(chat_id)
    if not webhook or "access_token=" not in webhook:
        return False
    body = {
        "msgtype": "actionCard",
        "actionCard": {
            # 机器人安全关键词校验要求消息里含关键词，否则 errcode 310000
            "title": f"{_group_delivery(chat_id).keyword} {mask_sensitive(title)}",
            "text": strip_evidence_marks(mask_sensitive(markdown_text)),
            "hideAvatar": "0",
            "btnOrientation": "0",
            "singleTitle": btn_text,
            "singleURL": "https://www.dingtalk.com/",
        },
    }
    try:
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20)) as session, \
                session.post(_signed_webhook(chat_id), json=body) as resp:
            result = await resp.json(content_type=None)
            if resp.status == 200 and result.get("errcode") == 0:
                return True
            print(f"[WARN] actionCard 发送失败: {result}")
    except Exception as e:
        print(f"[WARN] actionCard 异常: {e}")
    return False
