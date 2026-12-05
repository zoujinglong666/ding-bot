import aiohttp
import asyncio
import base64 as b64lib
import hashlib
import json
import os
import time

import model_gateway
from chat_tools import (
    resolve_full_cid,
)
from dws_client import (
    run_dws,
)


AGNES_BASE_URL = model_gateway.primary_base()
AGNES_ROOT = AGNES_BASE_URL.rsplit("/v1", 1)[0]


# 图片模型（文生图）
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


async def generate_image(prompt: str, timeout: float = 150) -> str | None:
    """调 Agnes 图片模型生成图片，返回钉钉可加载的 URL；相同提示词命中内存缓存。"""
    prompt = (prompt or "").strip()
    if not prompt:
        return None
    cache_key = _image_cache_key(prompt)
    cached = _IMAGE_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < IMAGE_CACHE_TTL:
        print(f"[IMG] 命中缓存: {cached[1][:80]}")
        return cached[1]
    if cached:
        _IMAGE_CACHE.pop(cache_key, None)
    body = {
        "model": IMAGE_MODEL,
        "prompt": prompt,
        "size": IMAGE_SIZE,
        "response_format": "url",  # 裸 HTTP 调用必须放顶层（extra_body 只属于 SDK）
    }
    headers = {"Authorization": f"Bearer {os.getenv('AGNES_API_KEY')}"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.post(f"{AGNES_BASE_URL}/images/generations", json=body, headers=headers) as resp:
                result = await resp.json(content_type=None)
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
                print(f"[ERROR] 图片生成失败: {str(result)[:300]}")
                return None
            print(f"[IMG] 生成成功: {url[:80]}")
            final_url = url
            # Agnes 图床在 storage.googleapis.com，钉钉大概率加载不出，下载后中转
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
            return final_url
    except asyncio.TimeoutError:
        print("[ERROR] 图片模型调用超时")
        return None
    except Exception as e:
        print(f"[ERROR] 图片模型调用异常: {e}")
        return None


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
