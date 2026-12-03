import aiohttp
import asyncio
import base64 as b64lib
import contextvars
import hashlib
import hmac
import os
import time
import urllib.parse
from agent_intent import (
    ROBOT_NAME,
)
from dws_client import (
    mask_sensitive,
)


ROBOT_WEBHOOK = os.getenv(
    "ROBOT_WEBHOOK",
    f"https://oapi.dingtalk.com/robot/send?access_token={os.getenv('ROBOT_ACCESS_TOKEN', '')}",
).strip()
# 机器人安全关键词（钉钉校验消息标题包含即可，正文保持干净）
REPLY_KEYWORD = os.getenv("REPLY_KEYWORD", f"@{ROBOT_NAME}").strip()


# webhook 加签（机器人安全设置选「加签」时必填，SEC 开头）
ROBOT_SECRET = os.getenv("ROBOT_SECRET", "").strip()


PERMANENT_ERRCODES = {310000, 400101, 400403, 400404}  # 关键词/权限/参数类错误，重试无意义
# 钉钉 errcode=-1「系统繁忙」可能是请求已受理但响应丢失；重试会造成群里重复消息。
AMBIGUOUS_ERRCODES = {-1}
SEND_DEDUPE_WINDOW = 15  # 同一内容 15 秒内不重复投递
_recent_sends: dict[str, float] = {}
# 去重必须限定在「同一次请求」内：不同人先后问出相同问题、得到相同答案时，
# 若只按内容去重会把后一条吞掉。作用域由请求入口绑定 trace_id，天然互不干扰。
_SEND_SCOPE: contextvars.ContextVar[str] = contextvars.ContextVar("send_scope", default="")


def bind_send_scope(scope: str) -> object:
    """绑定当前请求的消息去重作用域，返回用于复位的 token。"""
    return _SEND_SCOPE.set(str(scope or ""))


def reset_send_scope(token: object) -> None:
    """请求结束时复位作用域，避免污染同一 worker 的后续请求。"""
    _SEND_SCOPE.reset(token)


def _signed_webhook() -> str:
    """机器人开启「加签」时生成带 timestamp/sign 的 webhook 地址"""
    if not ROBOT_SECRET:
        return ROBOT_WEBHOOK
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{ROBOT_SECRET}"
    digest = hmac.new(ROBOT_SECRET.encode("utf-8"), string_to_sign.encode("utf-8"),
                      hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(b64lib.b64encode(digest))
    return f"{ROBOT_WEBHOOK}&timestamp={ts}&sign={sign}"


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


async def _post_chunk(text: str, dedupe_key: str) -> bool:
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
        "markdown": {"title": f"{REPLY_KEYWORD} AI回复", "text": text},
    }
    for attempt in range(3):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.post(_signed_webhook(), json=body) as resp:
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
        if attempt < 2:
            await asyncio.sleep(2)
    return False


async def send_reply(chat_id_unused: str, text: str) -> bool:
    """通过机器人 webhook 发送回复；长内容按行分片发送，不再截断。"""
    if not ROBOT_WEBHOOK or "access_token=" not in ROBOT_WEBHOOK:
        print("[ERROR] 未配置机器人 webhook（ROBOT_ACCESS_TOKEN）")
        return False
    text = mask_sensitive(text or "")
    if not text.strip():
        text = "（空回复）"
    chunks = _split_text(text)
    results = []
    for idx, chunk in enumerate(chunks):
        if idx:
            chunk = f"（续）\n{chunk}"
        key = f"{chat_id_unused}|{_SEND_SCOPE.get()}|{hashlib.sha256(chunk.encode('utf-8')).hexdigest()}"
        results.append(await _post_chunk(chunk, key))
    return all(results)


async def send_action_card(title: str, markdown_text: str, btn_text: str = "知道了") -> bool:
    """webhook 原生卡片消息（actionCard）：比纯 markdown 美观，带一个按钮"""
    if not ROBOT_WEBHOOK or "access_token=" not in ROBOT_WEBHOOK:
        return False
    body = {
        "msgtype": "actionCard",
        "actionCard": {
            # 机器人安全关键词校验要求消息里含关键词，否则 errcode 310000
            "title": f"{REPLY_KEYWORD} {mask_sensitive(title)}",
            "text": mask_sensitive(markdown_text),
            "hideAvatar": "0",
            "btnOrientation": "0",
            "singleTitle": btn_text,
            "singleURL": "https://www.dingtalk.com/",
        },
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(_signed_webhook(), json=body) as resp:
                result = await resp.json(content_type=None)
                if resp.status == 200 and result.get("errcode") == 0:
                    return True
                print(f"[WARN] actionCard 发送失败: {result}")
    except Exception as e:
        print(f"[WARN] actionCard 异常: {e}")
    return False
