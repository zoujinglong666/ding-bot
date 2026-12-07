# -*- coding: utf-8 -*-
"""
钉钉单向定时推送机器人
按配置的时间点，让 Agnes AI 生成内容并推送到群里（不依赖 Outgoing，仅需 webhook）
"""
import asyncio
import base64
import hashlib
import hmac
import os
import sys
import time
import urllib.parse

import aiohttp
import schedule
from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_core.triggers import TRIGGER_CLOCK, emit_trigger
from agent_core.dreaming import dream
from memory_store import MemoryStore
import model_gateway

# override=True：.env 优先于系统环境变量
load_dotenv(override=True)

PUSH_WEBHOOK = os.getenv("PUSH_WEBHOOK", "").strip()
PUSH_KEYWORD = os.getenv("PUSH_KEYWORD", "").strip()
# 加签密钥（SEC开头），机器人若开启加签校验则必填
PUSH_SECRET = os.getenv("PUSH_SECRET", "").strip()
# 格式: "HH:MM|任务名|提示词[|images]" 或 "Nm|任务名|提示词[|images]"（每N分钟一次，多任务用分号分隔）
# 第4段写 images 表示该任务附带两张 AI 生成图片
PUSH_TASKS = os.getenv("PUSH_TASKS", "").strip()

# 带图任务：从百度图片搜索随机爬取，下载后转存图床（去除防盗链，钉钉可正常显示）
BAIDU_WORDS = ["美女写真", "清新美女", "美女壁纸", "气质美女", "美女街拍"]
BAIDU_ACJSON = "https://image.baidu.com/search/acjson"
LITTERBOX_API = "https://litterbox.catbox.moe/resources/internals/api.php"
# 记录最近用过的原图 URL，避免重复推送同一张图
used_image_urls: set[str] = set()

# 头条热榜接口（微博接口需登录，头条可直接访问）
TOUTIAO_HOT = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"

# 「今天吃什么」随机菜单
FOODS = [
    "麻辣烫", "黄焖鸡米饭", "兰州拉面", "螺蛳粉", "沙县小吃", "重庆小面",
    "饺子", "汉堡炸鸡", "披萨", "寿司", "烤肉拌饭", "牛肉面", "煎饼果子",
    "麻辣香锅", "猪肚鸡", "酸菜鱼", "咖喱饭", "炒饭", "冒菜", "铁板烧",
]

# 推送时间窗口：只在工作时间内推送，其他时间静默
WORK_START = os.getenv("WORK_START", "09:00")
WORK_END = os.getenv("WORK_END", "18:30")


def in_work_hours(now_str: str | None = None) -> bool:
    from datetime import datetime
    now_dt = datetime.now()
    now = now_str or now_dt.strftime("%H:%M")
    # 周末静默（5=周六 6=周日）
    if not now_str and now_dt.weekday() >= 5:
        return False
    return WORK_START <= now <= WORK_END

AGNES_BASE_URL = model_gateway.primary_base()
AGNES_MODEL = model_gateway.primary_model()

ai_client = AsyncOpenAI(
    api_key=os.getenv("AGNES_API_KEY"), base_url=AGNES_BASE_URL
)


async def generate(prompt: str) -> str:
    from datetime import datetime
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    weekday = "一二三四五六日"[now.weekday()]
    current_time = now.strftime("%H:%M")
    resp = await ai_client.chat.completions.create(
        model=AGNES_MODEL,
        messages=[
            {"role": "system", "content": (
                "你是钉钉群的内容推送助手，输出简洁美观、适合群聊阅读，使用 markdown 格式。"
                "文案中如提到具体时刻或日期，只能使用下面提供的「当前时刻」和「今天」，"
                "禁止自行推算、提前、延后或编造其他时间。")},
            {"role": "user", "content": (
                f"今天是 {today}（星期{weekday}），当前时刻 {current_time}。\n\n{prompt}")},
        ],
        max_tokens=1024,
        temperature=0.8,
    )
    return resp.choices[0].message.content or ""


def signed_url() -> str:
    """机器人开启加签时，生成带 timestamp 和 sign 的 webhook 地址"""
    if not PUSH_SECRET:
        return PUSH_WEBHOOK
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{PUSH_SECRET}"
    hmac_code = hmac.new(PUSH_SECRET.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    return f"{PUSH_WEBHOOK}&timestamp={ts}&sign={sign}"


async def push(session: aiohttp.ClientSession, title: str, text: str) -> bool:
    # 关键词只放标题即可通过钉钉安全校验，正文保持干净
    if PUSH_KEYWORD:
        title = f"{PUSH_KEYWORD} {title}"
    body = {"msgtype": "markdown", "markdown": {"title": title, "text": text}}
    async with session.post(signed_url(), json=body, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        result = await resp.json()
        ok = resp.status == 200 and result.get("errcode") == 0
        print(f"[PUSH] {title} -> {'成功' if ok else result}")
        return ok


async def rehost(session: aiohttp.ClientSession, body: bytes) -> str | None:
    """把图片字节上传图床，返回直链 URL。优先 imgbb（国内可访问），失败回退 litterbox"""
    # 1. imgbb：需要 .env 配置 IMGBB_API_KEY（免费注册 api.imgbb.com）
    imgbb_key = os.getenv("IMGBB_API_KEY", "").strip()
    if imgbb_key:
        form = aiohttp.FormData()
        form.add_field("image", base64.b64encode(body).decode())
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
                async with s.post(
                    f"https://api.imgbb.com/1/upload?key={imgbb_key}",
                    data=form,
                    headers={"User-Agent": "Mozilla/5.0"},
                ) as resp:
                    result = await resp.json()
                    url = (result.get("data") or {}).get("url")
                    if url:
                        return url
                    print(f"[WARN] imgbb 上传失败: {str(result)[:150]}")
        except Exception as e:
            print(f"[ERROR] imgbb 异常: {e}")
    # 2. litterbox 兜底（匿名但 IP 被限频时会 403，且国内加载不稳定）
    form = aiohttp.FormData()
    form.add_field("reqtype", "fileupload")
    form.add_field("time", "72h")
    form.add_field("fileToUpload", body, filename="img.jpg", content_type="image/jpeg")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as direct:
            async with direct.post(LITTERBOX_API, data=form) as resp:
                url = (await resp.text()).strip()
                if url.startswith("http"):
                    return url
                print(f"[WARN] litterbox 上传失败: {url[:100]}")
    except Exception as e:
        print(f"[ERROR] 图床上传异常: {e}")
    return None


# wallhaven 高清壁纸接口（无需 Key，返回 1920px 级别原图）
WALLHAVEN_API = "https://wallhaven.cc/api/v1/search"
WALLHAVEN_WORDS = [
    "beautiful girl", "girl portrait", "asian woman", "woman",
]
WALLHAVEN_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://wallhaven.cc/",
    "Accept": "application/json",
}


async def fetch_wallhaven_urls(count: int = 2) -> list[str]:
    """从 wallhaven 抓取高清美女图片（人物类、全年龄向），转存图床后返回直链"""
    import random
    import json as jsonlib
    hosted = []
    # trust_env=True：使用系统代理访问 wallhaven（该站需代理才能稳定连通）
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=90, connect=30),
        headers=WALLHAVEN_HEADERS, trust_env=True,
    ) as session:
        word = random.choice(WALLHAVEN_WORDS)
        params = {
            "q": word, "categories": "010", "purity": "100",
            "atleast": "1200x800", "sorting": "random",
        }
        data = None
        for attempt in range(3):  # 网络波动重试
            try:
                async with session.get(WALLHAVEN_API, params=params) as resp:
                    data = jsonlib.loads(await resp.text())
                break
            except Exception as e:
                print(f"[WARN] wallhaven 搜索第{attempt + 1}次失败: {e}")
                await asyncio.sleep(2)
        if not data:
            return []
        candidates = [d.get("path") for d in data.get("data", []) if d.get("path")]
        random.shuffle(candidates)
        print(f"[IMG] wallhaven「{word}」候选 {len(candidates)} 张")
        for src in candidates:
            if len(hosted) >= count:
                break
            if src in used_image_urls:
                continue
            try:
                async with session.get(src) as resp:
                    if resp.status != 200 or "image" not in resp.headers.get("Content-Type", ""):
                        continue
                    body = await resp.read()
                    if len(body) < 102400:  # 高清图至少 100KB，过滤缩略图
                        continue
            except Exception as e:
                print(f"[WARN] 图片下载失败 {src[:60]}: {e}")
                continue
            url = await rehost(session, body)
            if url:
                used_image_urls.add(src)
                hosted.append(url)
    return hosted


async def get_beauty_images(count: int = 2) -> list[str]:
    """美女图：优先 wallhaven 高清源，失败回退百度"""
    urls = await fetch_wallhaven_urls(count)
    if len(urls) < count:
        print(f"[IMG] wallhaven 仅获取 {len(urls)} 张，回退百度补充")
        need = count - len(urls)
        urls += (await make_image_urls(need)) if need > 0 else []
    return urls


async def make_image_urls(count: int = 2, keyword: str | None = None) -> list[str]:
    """从百度图片爬取 count 张图（可指定关键词），转存图床后返回直链 URL"""
    import random
    import json as jsonlib
    hosted = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://image.baidu.com/",
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60), headers=headers) as session:
        # 1. 随机关键词 + 随机翻页，保证每次结果不同
        word = keyword or random.choice(BAIDU_WORDS)
        pn = random.randint(0, 400)
        params = {
            "tn": "resultjson_com", "ipn": "rj", "word": word, "queryWord": word,
            "pn": pn, "rn": 30, "ie": "utf-8", "oe": "utf-8",
            "ct": 201326592, "lm": -1, "cl": 2,
        }
        try:
            async with session.get(BAIDU_ACJSON, params=params) as resp:
                data = jsonlib.loads(await resp.text())
        except Exception as e:
            print(f"[ERROR] 百度图片搜索失败: {e}")
            return []
        candidates = [d.get("middleURL") or d.get("thumbURL") for d in data.get("data", [])]
        candidates = [u for u in candidates if u]
        random.shuffle(candidates)
        print(f"[IMG] 关键词「{word}」pn={pn}，候选 {len(candidates)} 张")

        # 2. 逐张下载 -> 转存图床，直到凑够 count 张
        for src in candidates:
            if len(hosted) >= count:
                break
            if src in used_image_urls:
                continue
            try:
                async with session.get(src) as resp:
                    if resp.status != 200 or "image" not in resp.headers.get("Content-Type", ""):
                        continue
                    body = await resp.read()
                    if len(body) < 20480:  # 太小的图（图标/表情）跳过
                        continue
            except Exception as e:
                print(f"[WARN] 图片下载失败 {src[:60]}: {e}")
                continue
            url = await rehost(session, body)
            if url:
                used_image_urls.add(src)
                hosted.append(url)
        # 防止集合无限增长
        if len(used_image_urls) > 500:
            used_image_urls.clear()
    return hosted


def image_markdown(urls: list[str]) -> str:
    if not urls:
        return ""
    return "\n\n" + "\n\n".join(f"![]({u})" for u in urls)


async def fetch_toutiao_hot(top_n: int = 15) -> list[str]:
    """抓取头条热榜前 top_n 条，返回 '标题(热度)' 列表"""
    import json as jsonlib
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30), headers=headers) as session:
        async with session.get(TOUTIAO_HOT) as resp:
            data = jsonlib.loads(await resp.text())
    items = data.get("data", [])[:top_n]
    lines = []
    for i, it in enumerate(items, 1):
        title = it.get("Title", "").strip()
        hot = it.get("HotValue")
        lines.append(f"{i}. {title}" + (f"（热度 {hot}）" if hot else ""))
    return lines


async def run_task(task_name: str, prompt: str, flags: tuple = ()):
    from datetime import datetime
    if not in_work_hours():
        reason = "周末静默" if datetime.now().weekday() >= 5 else f"不在推送时间窗口 {WORK_START}-{WORK_END}"
        print(f"[SKIP] {task_name}: {reason}")
        return
    flags = set(flags)
    try:
        real_prompt = prompt
        if "hotnews" in flags:
            hot = await fetch_toutiao_hot(15)
            if not hot:
                print("[WARN] 热榜抓取为空，跳过本次")
                return
            real_prompt = (
                f"{prompt}\n\n以下是刚抓取的今日头条热榜：\n" + "\n".join(hot)
                + "\n\n请整理成一份轻松有趣的「吃瓜快报」，按热度排序列出要点，"
                "对前3条各用一句话点评，其余一句话带过，结尾加一句互动话术。"
            )
        dish = None
        if "food" in flags:
            import random
            dish = random.choice(FOODS)
            real_prompt = (
                f"今天午餐请全员吃「{dish}」！{prompt}，"
                f"请围绕「{dish}」写一段100字内的有趣推荐，突出它好吃的理由。"
            )
        text = await generate(real_prompt)
    except Exception as e:
        print(f"[ERROR] AI 生成失败: {e}")
        return
    if len(text) > 4000:
        text = text[:4000] + "\n\n...（内容过长已截断）"
    images_ok = True
    if "images" in flags or ("food" in flags and dish):
        count = 1 if dish else 2
        keyword = f"{dish} 美食 高清实拍" if dish else None
        if dish:
            urls = await make_image_urls(count, keyword)
        else:
            urls = await get_beauty_images(count)
        images_ok = bool(urls)
        print(f"[IMG] {'成功获取' if images_ok else '未获取到'} "
              f"{len(urls)}/{count} 张图片")
        if not images_ok:
            print(f"[PUSH] {task_name} 图片源失败，本次只推送文本，不计为成功")
        text += image_markdown(urls)
    async with aiohttp.ClientSession() as session:
        delivered = await push(session, task_name, text)
        delivered = bool(delivered) and images_ok
    emit_trigger(
        TRIGGER_CLOCK, "push_bot",
        evidence={"task": task_name, "flags": sorted(flags),
                  "text_len": len(text), "delivered": bool(delivered)},
    )


def parse_tasks():
    tasks = []
    for part in PUSH_TASKS.replace("；", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        pieces = [p.strip() for p in part.split("|")]
        if len(pieces) not in (3, 4):
            print(f"[WARN] 任务格式错误（应为 时间|名称|提示词[|标志]）: {part}")
            continue
        # 第4段为逗号分隔的标志: images / hotnews / food
        flags = tuple(f.strip() for f in pieces[3].split(",")) if len(pieces) == 4 else ()
        tasks.append((pieces[0], pieces[1], pieces[2], flags))
    return tasks


async def test_push(task_name: str | None = None):
    """立即推送一条测试消息，可指定任务名"""
    tasks = parse_tasks()
    if not tasks:
        await run_task("测试推送", "请生成一条简短的测试消息，告诉我推送通道已就绪。")
        return
    task = next((t for t in tasks if t[1] == task_name), tasks[0])
    print(f"[TEST] 推送任务「{task[1]}」")
    await run_task(task[1], task[2], task[3])


# 决策健康度日报：可选定时推送（HEALTH_REPORT_TIME=HH:MM 开启，留空则只在手动执行时出报告）
HEALTH_REPORT_TIME = os.getenv("HEALTH_REPORT_TIME", "").strip()
HEALTH_REPORT_HOURS = float(os.getenv("HEALTH_REPORT_HOURS", "24"))
# 离线记忆巩固：默认手动执行；设置 DREAM_TIME=03:30 后随定时进程每天运行。
DREAM_TIME = os.getenv("DREAM_TIME", "").strip()


async def push_health_report(hours: float | None = None) -> bool:
    """把主动决策健康度报告推到群里。

    报告内容完全由本地 SQLite 统计得出，不调模型、不产生额外 token 成本。
    """
    from agent_core import health_report
    try:
        text = health_report.build_report(hours or HEALTH_REPORT_HOURS)
    except Exception as exc:
        print(f"[ERROR] 健康度报告生成失败: {type(exc).__name__}: {exc}")
        return False
    print(text)
    if not PUSH_WEBHOOK:
        print("[SKIP] 未配置 PUSH_WEBHOOK，仅本地输出")
        return False
    async with aiohttp.ClientSession() as session:
        return await push(session, "主动决策健康度", text)


def run_dream() -> None:
    """离线巩固长期记忆；失败不影响定时推送主循环。"""
    db = os.getenv(
        "MEMORY_DB_PATH",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.sqlite"))
    store = MemoryStore(db)
    try:
        report = dream(store, os.getenv("MEMORY_NAMESPACE", "").strip())
        print(f"[DREAM] 离线巩固完成: {report}")
    except Exception as e:
        print(f"[DREAM] 离线巩固失败: {e}")
    finally:
        store.close()


def main():
    if not PUSH_WEBHOOK:
        raise SystemExit("请先在 .env 中填写 PUSH_WEBHOOK")
    if not PUSH_KEYWORD:
        print("[WARN] 未配置 PUSH_KEYWORD，若机器人设置了关键词校验将发送失败")

    if len(sys.argv) > 1 and sys.argv[1] == "test":
        task_name = sys.argv[2] if len(sys.argv) > 2 else None
        asyncio.run(test_push(task_name))
        return

    if len(sys.argv) > 1 and sys.argv[1] == "report":
        hours = float(sys.argv[2]) if len(sys.argv) > 2 else None
        asyncio.run(push_health_report(hours))
        return

    tasks = parse_tasks()
    if not tasks and not HEALTH_REPORT_TIME:
        raise SystemExit("请在 .env 的 PUSH_TASKS 中配置至少一个任务（或设置 HEALTH_REPORT_TIME）")

    for t, name, prompt, flags in tasks:
        if t.endswith("m") and t[:-1].isdigit():
            minutes = int(t[:-1])
            schedule.every(minutes).minutes.do(
                lambda n=name, p=prompt, f=flags: asyncio.run(run_task(n, p, f))
            )
            print(f"[PLAN] 每 {minutes} 分钟推送「{name}」" + (f"（{','.join(flags)}）" if flags else ""))
        else:
            schedule.every().day.at(t).do(
                lambda n=name, p=prompt, f=flags: asyncio.run(run_task(n, p, f))
            )
            print(f"[PLAN] 每日 {t} 推送「{name}」" + (f"（{','.join(flags)}）" if flags else ""))

    if HEALTH_REPORT_TIME:
        schedule.every().day.at(HEALTH_REPORT_TIME).do(
            lambda: asyncio.run(push_health_report()))
        print(f"[PLAN] 每日 {HEALTH_REPORT_TIME} 推送「主动决策健康度」"
              f"（统计近 {HEALTH_REPORT_HOURS:g} 小时）")

    if DREAM_TIME:
        schedule.every().day.at(DREAM_TIME).do(run_dream)
        print(f"[PLAN] 每日 {DREAM_TIME} 执行离线记忆巩固（dreaming）")

    print(f"定时推送已启动，共 {len(tasks)} 个任务"
          + ("（含健康度日报）" if HEALTH_REPORT_TIME else "") + "，等待调度...")
    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
