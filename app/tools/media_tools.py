import aiohttp
import asyncio
import base64 as b64lib
import hashlib
import json
import os
import re
import time

from app.integrations import model_gateway
from app.tools.chat_tools import (
    resolve_full_cid,
)
from app.integrations.dws_client import (
    run_dws,
)


# 出视频走 Agnes 独立网关：切换对话模型（GLM）不影响出视频。
# 出图已切到 SenseNova（见 _build_image_request），不再使用 Agnes 网关。
AGNES_BASE_URL = model_gateway.media_base()  # 仅供视频使用
AGNES_ROOT = AGNES_BASE_URL.rsplit("/v1", 1)[0]  # 仅供视频进度查询


def _build_image_request(prompt: str) -> tuple[str, dict, dict]:
    """构造 SenseNova 生图请求：(endpoint, body, headers)。

    生图的模型/端点/鉴权统一在此读取，方便测试锁定「全部使用 SenseNova」；
    base 与 key 复用 vision_tools 的唯一配置来源（同一平台同一密钥）。
    """
    body = {
        "model": model_gateway.image_model(),
        "prompt": prompt,
        "n": 1,
        "size": IMAGE_SIZE,
        "response_format": "url",
        "watermark": False,
    }
    headers = {"Authorization": f"Bearer {model_gateway.image_api_key()}"}
    endpoint = f"{model_gateway.image_base()}/images/generations"
    return endpoint, body, headers


# 图片模型（文生图）：缓存键需要模型名，保持模块级快照；请求构造走 _build_image_request
IMAGE_MODEL = model_gateway.image_model()
IMAGE_SIZE = "1024x1024"
IMAGE_CACHE_TTL = int(os.getenv("IMAGE_CACHE_TTL", "3600") or 3600)
_IMAGE_CACHE: dict[str, tuple[float, str]] = {}
# AI 判定要画图时输出的路由前缀
IMAGE_TAG = "[IMAGE]"
VIDEO_TAG = "[VIDEO]"  # 视频生成路由标记（agnes-video-2.5-flash）


async def rehost_bytes(session: aiohttp.ClientSession, data: bytes) -> str | None:
    """图片中转：imgbb（国内可访问，优先）-> litterbox 兜底，保证钉钉能加载"""
    imgbb_key = os.getenv("IMGBB_API_KEY", "").strip()
    if imgbb_key:
        form = aiohttp.FormData()
        form.add_field("image", b64lib.b64encode(data).decode())
        try:
            async with session.post(
                f"https://api.imgbb.com/1/upload?key={imgbb_key}", data=form,
                headers={"User-Agent": "Mozilla/5.0"},
            ) as resp:
                url = ((await resp.json()).get("data") or {}).get("url")
                if url:
                    return url
        except Exception as e:
            print(f"[WARN] imgbb 上传失败: {e}")
    form = aiohttp.FormData()
    form.add_field("reqtype", "fileupload")
    form.add_field("time", "72h")
    form.add_field("fileToUpload", data, filename="img.png", content_type="image/png")
    try:
        async with session.post(
            "https://litterbox.catbox.moe/resources/internals/api.php", data=form,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as resp:
            url = (await resp.text()).strip()
            if url.startswith("http"):
                return url
    except Exception as e:
        print(f"[WARN] litterbox 上传失败: {e}")
    return None


def _image_cache_key(prompt: str) -> str:
    """缓存键包含模型与尺寸，参数变更时不会读到旧图。"""
    raw = f"{IMAGE_MODEL}|{IMAGE_SIZE}|{prompt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _remember_image(cache_key: str, url: str) -> None:
    """缓存生成结果，并限制条目数上限，避免长跑进程无限增长。"""
    _IMAGE_CACHE[cache_key] = (time.time(), url)
    if len(_IMAGE_CACHE) > 200:
        now = time.time()
        for key, (ts, _) in list(_IMAGE_CACHE.items()):
            if now - ts >= IMAGE_CACHE_TTL:
                _IMAGE_CACHE.pop(key, None)
        while len(_IMAGE_CACHE) > 200:
            _IMAGE_CACHE.pop(next(iter(_IMAGE_CACHE)))


IMAGE_FAIL_NETWORK = "network"
IMAGE_FAIL_CONTENT = "content"
IMAGE_FAIL_EMPTY = "empty"
IMAGE_FAIL_UNKNOWN = "unknown"

_IMAGE_POLICY_RE = re.compile(
    r"(content.?policy|safety|moderation|inappropriate|blocked|unsafe|"
    r"敏感|违规|不当|涉政|色情|审核|拦截)", re.I)


def _classify_image_failure(reason: str, detail: str = "") -> str:
    """把图片生成的失败原因归一成可给用户解释的类别。"""
    # 2026-12-08 修复：内容拦截信号优先于“空结果”。
    # 原因：服务端常常用空 data + error 文案表达安全拦截，先看空结果会误报成“没返回”。
    if _IMAGE_POLICY_RE.search(detail or ""):
        return IMAGE_FAIL_CONTENT
    if reason in {IMAGE_FAIL_NETWORK, IMAGE_FAIL_CONTENT, IMAGE_FAIL_EMPTY}:
        return reason
    return IMAGE_FAIL_UNKNOWN


async def _generate_image_once(prompt: str, timeout: float) -> tuple[str | None, str]:
    """单次图片生成：返回 (URL, 失败原因)，原因供重试和分类提示使用。"""
    prompt = (prompt or "").strip()
    if not prompt:
        return None, IMAGE_FAIL_EMPTY
    cache_key = _image_cache_key(prompt)
    cached = _IMAGE_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < IMAGE_CACHE_TTL:
        print(f"[IMG] 命中缓存: {cached[1][:80]}")
        return cached[1], ""
    if cached:
        _IMAGE_CACHE.pop(cache_key, None)
    endpoint, body, headers = _build_image_request(prompt)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.post(endpoint, json=body, headers=headers) as resp:
                result = await resp.json(content_type=None)
            detail = str(result)[:300]
            item = (result.get("data") or [{}])[0] if isinstance(result, dict) else {}
            url = item.get("url") if isinstance(item, dict) else None
            if not url and isinstance(item, dict) and item.get("b64_json"):
                # 兼容服务端返回 base64 的情况
                try:
                    raw = b64lib.b64decode(item["b64_json"])
                    url = await rehost_bytes(session, raw) if raw else None
                except Exception as e:
                    print(f"[WARN] b64 图片解码/中转失败: {e}")
            if not url:
                print(f"[ERROR] 图片生成失败: {detail}")
                return None, _classify_image_failure(IMAGE_FAIL_EMPTY, detail)
            print(f"[IMG] 生成成功: {url[:80]}")
            final_url = url
            # SenseNova 返回临时链接，钉钉对外部图床加载不稳定，下载后转存到稳定图床
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    if resp.status == 200:
                        hosted = await rehost_bytes(session, await resp.read())
                        if hosted:
                            print(f"[IMG] 中转成功: {hosted[:80]}")
                            final_url = hosted
                        else:
                            print("[WARN] 中转失败，使用原始 URL")
            except Exception as e:
                print(f"[WARN] 图片下载失败，使用原始 URL: {e}")
            _remember_image(cache_key, final_url)
            return final_url, ""
    except (TimeoutError, aiohttp.ClientError, OSError) as e:
        # 2026-12-08 修复：网络类异常单独归类，便于重试和差异化提示。
        # 原因：线上「信号灯超时 / Cannot connect to host」统一返回 None，
        # 调用方只能说“换个描述”，误导用户以为是提示词问题。
        print(f"[ERROR] 图片模型网络异常: {type(e).__name__}: {e}")
        return None, IMAGE_FAIL_NETWORK
    except Exception as e:
        print(f"[ERROR] 图片模型调用异常: {type(e).__name__}: {e}")
        return None, IMAGE_FAIL_UNKNOWN


async def generate_image_ex(prompt: str, timeout: float = 150,
                            retries: int = 1) -> tuple[str | None, str]:
    """带一次重试的图片生成；返回 (URL, 失败原因)。

    2026-12-08 修复：网络/空结果/未知异常自动重试 1 次，内容拦截不重试。
    原因：线上一次 TCP 连接超时就直接失败，重试成本远低于用户重新发一遍。
    """
    attempts = max(1, int(retries) + 1)
    per_attempt = max(5.0, float(timeout) / attempts)
    last_reason = IMAGE_FAIL_UNKNOWN
    for i in range(attempts):
        url, reason = await _generate_image_once(prompt, per_attempt)
        if url:
            return url, ""
        last_reason = reason
        if reason == IMAGE_FAIL_CONTENT:
            break
        if i + 1 < attempts:
            print(f"[IMG] 第 {i + 1} 次生成失败({reason})，自动重试一次")
    return None, last_reason


async def generate_image(prompt: str, timeout: float = 150) -> str | None:
    """兼容旧调用：只返回 URL；内部已具备一次失败重试。"""
    url, _reason = await generate_image_ex(prompt, timeout=timeout, retries=1)
    return url


VIDEO_MODEL = model_gateway.video_model()  # POST /v1/videos，轮询 /agnesapi?video_id=


MAX_INBOUND_IMAGE = int(os.getenv("MAX_INBOUND_IMAGE_MB", "8")) * 1024 * 1024


def _agnes_headers() -> dict:
    return {"Authorization": f"Bearer {os.getenv('AGNES_API_KEY', '')}"}


async def send_video_file(chat_id: str, path: str) -> bool:
    """以 user 身份把本地视频文件发到群（webhook 不支持视频，走 dws）"""
    rel = os.path.relpath(path, os.path.abspath("."))
    raw = await run_dws(["chat", "+messages-send", "--as", "user",
                         "--group", await resolve_full_cid(chat_id),
                         "--msg-type", "video", "--file", rel, "--yes", "--format", "json"], timeout=120)
    try:
        d = json.loads(raw.strip())
        if d.get("ok"):
            return True
    except (json.JSONDecodeError, AttributeError):
        pass
    print(f"[VIDEO] 视频文件发送失败: {raw[:150]}")
    return False


def _video_queue_full(status: int, body_text: str) -> bool:
    """视频接口是否属于「通道排队已满」（503 或 video_queue_full）"""
    return status == 503 or "video_queue_full" in (body_text or "")


async def _create_video_task(body: dict, headers: dict,
                             attempts: int = 3, base_delay: int = 20) -> tuple[str, str, bool]:
    """创建视频任务：返回 (video_id, 错误描述, 是否排队满)；排队满时退避重试"""
    last_err = ""
    queue_full = False
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
        for i in range(max(1, attempts)):
            queue_full = False
            try:
                async with s.post(f"{AGNES_BASE_URL}/videos", json=body, headers=headers) as r:
                    txt = await r.text()
                    if r.status == 200:
                        try:
                            d = json.loads(txt)
                        except json.JSONDecodeError:
                            d = {}
                        vid = d.get("video_id") or d.get("id") or d.get("task_id") or ""
                        if vid:
                            return str(vid), "", False
                        last_err = "接口未返回视频 ID"
                    else:
                        queue_full = _video_queue_full(r.status, txt)
                        last_err = f"HTTP {r.status}"
                        print(f"[VIDEO] 创建第{i + 1}次失败 HTTP {r.status}: {txt[:120]}")
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"[:80]
                print(f"[VIDEO] 创建异常: {e}")
            if i < attempts - 1:
                await asyncio.sleep(max(1, base_delay) * (2 ** i))
    return "", last_err, queue_full
