from datetime import datetime
import aiohttp
import asyncio
import base64 as b64lib
import json
import os
import random
import re
import time
import urllib.parse
from app.intent.agent_intent import (
    _ask_text,
)
from app.agent_core.semantic_labels import classify
from app.agent_core.turn import say
from app.runtime import message_delivery
from app.flows.commit_review import review_commit
from app.config.ci_config import (
    GITLAB_BASE_URL, GITLAB_BRANCH, GITLAB_PROJECT, GITLAB_VERIFY,
)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


async def _say(text: str, chat_id: str = "") -> bool:
    """通知类文本的唯一出口：与回合答复同经 `app.agent_core.turn.compose_turn`。

    构建播报 / 提交播报 / 日报都在回合之外触发，没有本轮历史可写，所以只投递。
    `send_reply` 在调用时从 `message_delivery` 取，回放边界（seam）才能在录制/放音
    时替换掉它；写成 import 时就绑定会绕过那条边界。
    """
    return await say(chat_id, text, send=message_delivery.send_reply, tag="NOTICE")


# GitLab 提交播报：有人往测试分支提交就发鼓励，并每晚生成工作日报
GITLAB_TOKEN = os.getenv("GITLAB_TOKEN", "").strip()
# 同时监听 test / dev；管理员在这两个分支提交后自动触发对应 Jenkins 任务。
GITLAB_WATCH_BRANCHES = list(dict.fromkeys(
    [b.strip() for b in os.getenv("GITLAB_WATCH_BRANCHES", f"{GITLAB_BRANCH},dev").split(",")
     if b.strip()]))
GITLAB_POLL_SECONDS = max(30, int(os.getenv("GITLAB_POLL_SECONDS", "90") or 90))
DAILY_REPORT_AT = os.getenv("DAILY_REPORT_AT", "18:00").strip()
GITLAB_STATE_FILE = os.path.join(_PROJECT_ROOT, "gitlab_state.json")
GITLAB_ENABLED = bool(GITLAB_TOKEN)

# Jenkins：有新提交时询问是否自动构建
JENKINS_BASE_URL = os.getenv("JENKINS_BASE_URL", "https://jenkins.dev.ctonetech.net").rstrip("/")
JENKINS_JOB = os.getenv("JENKINS_JOB", "test.ctmy_erp_vue").strip()
JENKINS_JOB_URL = os.getenv(
    "JENKINS_JOB_URL",
    "https://jenkins.dev.ctonetech.net/view/%20%E6%B5%8B%E8%AF%95%E7%8E%AF%E5%A2%83/job/test.ctmy_erp_vue/",
).strip()
JENKINS_DEV_JOB = os.getenv("JENKINS_DEV_JOB", "dev.ctmy_erp_vue").strip()
JENKINS_DEV_JOB_URL = os.getenv(
    "JENKINS_DEV_JOB_URL",
    "https://jenkins.dev.ctonetech.net/job/dev.ctmy_erp_vue/",
).strip()
# 提交作者姓名/邮箱命中任一即为管理员提交，可跳过确认直接构建。
ADMIN_COMMIT_AUTHORS = tuple(x.strip().lower() for x in os.getenv(
    "ADMIN_COMMIT_AUTHORS", os.getenv("ADMIN_NAMES", "")).replace("；", ";").replace(",", ";").split(";")
    if x.strip())
ADMIN_COMMIT_EMAILS = tuple(x.strip().lower() for x in os.getenv(
    "ADMIN_COMMIT_EMAILS", "").replace("；", ";").replace(",", ";").split(";")
    if x.strip())
JENKINS_USER = os.getenv("JENKINS_USER", "").strip()
JENKINS_API_TOKEN = os.getenv("JENKINS_API_TOKEN", "").strip()
JENKINS_ENABLED = bool(JENKINS_USER and JENKINS_API_TOKEN)
BUILD_PROMPT_TTL = int(os.getenv("BUILD_PROMPT_TTL_MIN", "30")) * 60
BUILD_MONITOR_TIMEOUT = int(os.getenv("BUILD_MONITOR_TIMEOUT_MIN", "30")) * 60
# 排它任务冲突：等待一段时间后自动重试一次（秒 / 次数）
JENKINS_RETRY_DELAY = int(os.getenv("JENKINS_EXCLUSIVE_RETRY_SECONDS", "120"))
JENKINS_RETRY_TIMES = int(os.getenv("JENKINS_EXCLUSIVE_RETRY_TIMES", "1"))


# ---------- GitLab 提交播报 & 每日工作日报 ----------
_PRAISE_TEMPLATES = (
    "🎉 全场起立！{name} 这一提交直接封神，test 分支的光都被你一个人吸走了！",
    "👏 掌声在哪里！{name} 这波操作堪称教科书级神作，代码一落，全场沸腾！",
    "🚀 点火升空！{name} 火力开到最大，test 分支进度条直接被你拉爆！",
    "💪 膜拜大佬！{name} 稳准狠一刀落下，bug 当场退散，团队战斗力瞬间拉满！",
    "🌟 闪耀登场！{name} 这记神级提交让整个测试分支都在发光，yyds！",
    "🔥 燃爆了！{name} 代码敲下的一刻，需求进度狂奔、咖啡机都跟着沸腾！",
    "🏆 冠军级操作！{name} 再次用实力证明：有你在，交付进度根本不用愁！",
)


def _load_gitlab_state() -> dict:
    try:
        with open(GITLAB_STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        data.setdefault("__version__", 1)
        return data
    except (OSError, ValueError):
        return {}


def _save_gitlab_state(state: dict) -> None:
    try:
        state.setdefault("__version__", 1)
        tmp = GITLAB_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, GITLAB_STATE_FILE)
    except OSError as e:
        print(f"[GITLAB] 状态保存失败: {e}")


async def _gitlab_commits(since_iso: str = "", per_page: int = 100,
                          branch: str | None = None) -> list[dict] | None:
    """拉取指定分支提交（新→旧）；失败返回 None，空列表表示确实没有提交"""
    if not GITLAB_TOKEN:
        return None
    url = (f"{GITLAB_BASE_URL}/api/v4/projects/"
           f"{urllib.parse.quote(GITLAB_PROJECT, safe='')}/repository/commits")
    params = {"ref_name": branch or GITLAB_BRANCH, "per_page": str(per_page)}
    if since_iso:
        params["since"] = since_iso
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url, params=params,
                               headers={"PRIVATE-TOKEN": GITLAB_TOKEN},
                               ssl=GITLAB_VERIFY) as resp:
            if resp.status != 200:
                body = (await resp.text())[:200]
                print(f"[GITLAB] HTTP {resp.status}: {body}")
                return None
            data = await resp.json(content_type=None)
            return data if isinstance(data, list) else None
    except Exception as e:
        print(f"[GITLAB] 拉取提交失败: {e}")
        return None


def _commit_line(c: dict) -> str:
    title = (c.get("title") or "").strip().replace("\n", " ")
    short = c.get("short_id") or str(c.get("id", ""))[:8]
    url = c.get("web_url") or ""
    link = f"[{short}]({url})" if url else short
    return f"- {title}（{link}）"


_MERGE_BRANCH_RE = re.compile(
    r"Merge (?:remote-tracking )?branch ['\"]?([^'\"\s]+)['\"]? into (\S+)", re.I)
_MERGE_PR_RE = re.compile(r"Merge pull request #\d+ from ([^\s]+) into (\S+)", re.I)
# 日报过滤用：GitLab 合并标题形态很多（branch / PR / remote-tracking / of <url> into），
# 统一按开头 Merge 识别，避免某个变体漏进日报。
_MERGE_TITLE_RE = re.compile(r"^Merge\b", re.I)


def _commit_summary(c: dict) -> str:
    """merge 提交明确展示「来源分支 → 目标分支」，保留原始标题。"""
    title = (c.get("title") or "").strip().replace("\n", " ")
    m = _MERGE_BRANCH_RE.search(title) or _MERGE_PR_RE.search(title)
    if not m:
        return title
    source = m.group(1).strip().replace("origin/", "", 1)
    target = m.group(2).strip().strip("'\"")
    return f"分支合并：{source} → {target}（{title}）"


def _is_dev_branch(branch: str) -> bool:
    return str(branch or "").strip().lower() == "dev"


def _job_for_branch(branch: str) -> str:
    return JENKINS_DEV_JOB if _is_dev_branch(branch) else JENKINS_JOB


def _job_url_for_branch(branch: str) -> str:
    return JENKINS_DEV_JOB_URL if _is_dev_branch(branch) else JENKINS_JOB_URL


def _job_api_for_branch(branch: str) -> str:
    job = urllib.parse.quote(_job_for_branch(branch), safe="")
    return (f"{JENKINS_BASE_URL}/job/{job}/api/json"
            f"?tree=inQueue,lastBuild[number,building,result,url,timestamp,duration]")


def _is_admin_commit(commit: dict) -> bool:
    author = str((commit or {}).get("author_name") or "").strip().lower()
    email = str((commit or {}).get("author_email") or "").strip().lower()
    return bool((author and author in ADMIN_COMMIT_AUTHORS)
                or (email and email in ADMIN_COMMIT_EMAILS))


async def _safe_review_commit(commit: dict) -> str:
    """审查失败不影响播报；只返回可合并进群消息的文本。"""
    try:
        return await review_commit(
            str(commit.get("id") or ""), str(commit.get("title") or ""))
    except Exception as e:
        print(f"[REVIEW] 审查跳过: {type(e).__name__}: {e}")
        return ""


async def _announce_new_commits(commits: list[dict], branch: str | None = None) -> None:
    """一批提交只发一条：集中夸赞 + 列表 + 审查提示，避免逐条刷屏。"""
    if not commits:
        return
    branch = branch or GITLAB_BRANCH
    authors = sorted({(c.get("author_name") or "未知").strip() for c in commits})
    praise = random.choice(_PRAISE_TEMPLATES).format(name="、".join(authors))
    lines = []
    for c in commits[:10]:
        short = c.get("short_id") or str(c.get("id", ""))[:8]
        url = str(c.get("web_url") or "").strip()
        link = f"[{short}]({url})" if url else short
        author = (c.get("author_name") or "未知").strip()
        lines.append(f"- {_commit_summary(c)}（{author} · {link}）")
    more = f"\n- …还有 {len(commits) - 10} 次提交" if len(commits) > 10 else ""
    header = ("🎉 史诗级集中提交" if len(commits) > 3 else "🎉 新提交降临")
    msg = (f"{praise}\n\n"
           f"{header} `{branch}` 分支，共 **{len(commits)}** 条提交：\n"
           + "\n".join(lines) + more)
    reviews = []
    for c in commits[:10]:
        review = await _safe_review_commit(c)
        if review:
            reviews.append(review)
        if len(reviews) >= 3:  # 最多附 3 条审查，避免刷屏
            break
    if reviews:
        msg += "\n\n" + "\n\n".join(reviews)
    await _say(msg)


# Jenkins 自动构建询问：有提交后发一次询问，30 分钟内回复「构建」即触发
pending_build_prompt: dict[str, float] = {}
# 构建结果托管任务（保持引用，避免被 GC）
BUILD_WATCHERS: dict[str, object] = {}
# 构建结果回传状态：进程重启后仍能补发最近一次构建结果
BUILD_STATE_FILE = os.path.join(
    _PROJECT_ROOT, "build_state.json")


def _load_build_state() -> dict:
    try:
        with open(BUILD_STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        data.setdefault("__version__", 1)
        return data
    except (OSError, ValueError):
        return {}


def _save_build_state(**updates) -> None:
    data = _load_build_state()
    data.update(updates)
    data.setdefault("__version__", 1)
    try:
        tmp = BUILD_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, BUILD_STATE_FILE)
    except OSError as e:
        print(f"[JENKINS] 构建状态写入失败: {e}")
# 支持「构建」以及「帮我构建一下」「构建测试环境」「重新构建」等直接命令
BUILD_REQUEST_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙|给我|再|直接)\s*)*"
    r"(?:自动构建|触发构建|开始构建|去构建|跑构建|重新构建|构建|build)"
    r"\s*(?:一下|下|一次|吧|呢|测试环境|test)?\s*[!！。.\s]*$", re.I)


def _is_build_request(text: str) -> bool:
    # 引用回复会被拼成「[引用消息] 原文...\n构建」多行文本，
    # 只看最后一行，否则整段匹配必然失败，退化到 LLM 规划后误调 search_web
    return bool(BUILD_REQUEST_RE.match(_ask_text(text)))


BRANCH_BUILD_RE = re.compile(
    r"^(?:请|麻烦|帮我|帮忙|给我)?\s*([A-Za-z0-9_./-]+)\s*>\s*([A-Za-z0-9_./-]+)"
    r"\s*(?:构建|build)?\s*[!！。.]?$", re.I)
DEV_BUILD_RE = re.compile(r"^(?:请|麻烦|帮我|帮忙)?\s*dev\s*(?:构建|build)\s*[!！。.]?$", re.I)


def requested_build_branches(question: str) -> tuple[str, str] | None:
    ask = _ask_text(question)
    match = BRANCH_BUILD_RE.fullmatch(ask)
    if match:
        return match.group(1), match.group(2)
    if DEV_BUILD_RE.fullmatch(ask):
        return "", "dev"
    return None


# 「test 环境现在什么状态」「构建跑得怎么样」：直接用 Jenkins 状态回答
ENV_STATUS_RE = re.compile(
    r"(?:test|测试|测试服)\s*(?:环境|服务器|站点|服)?\s*(?:现在|当前|目前)?\s*"
    r"(?:什么|啥|怎么样|如何)?\s*(?:状态|情况|正常吗|能用吗|可用吗|挂了没|起来了吗)", re.I)
PIPELINE_STATUS_RE = re.compile(
    r"(?:构建|流水线|部署|jenkins)\s*(?:状态|进度|结果|成功了吗|失败了吗|跑到哪|怎么样了)"
    r"|(?:是)?谁\s*(?:构建|触发|跑的|发起的)", re.I)


def _is_status_question(text: str) -> bool:
    ask = _ask_text(text)
    return bool(ask and (ENV_STATUS_RE.search(ask) or PIPELINE_STATUS_RE.search(ask)))


async def _jenkins_build_cause(build_url: str) -> str:
    """读取某次构建的触发人（Jenkins causes）"""
    if not build_url:
        return ""
    url = build_url.rstrip("/") + "/api/json?tree=actions[causes[userName,userId,shortDescription]]"
    info = await _jenkins_api_json(url)
    if not info:
        return ""
    for action in info.get("actions") or []:
        for cause in action.get("causes") or []:
            name = (cause.get("userName") or cause.get("shortDescription") or "").strip()
            if name:
                return re.sub(r"^(Started by user|Started by)\s+", "", name).strip()
    return ""


JENKINS_BUILD_URL_RE = re.compile(
    r"https?://[^\s]*?/job/[^/\s]+/\d+/?(?:console/?)?", re.I)
# 构建排障：模型已给出 build_troubleshoot/jenkins_log 时直接采信；
# 只有在模型只给 action/general 时，才用示例语义相似度兜底。
# 不再枚举「日志/控制台/报错/为什么失败」——换种说法就漏，是典型假智能。
_BUILD_LOG_INTENTS = frozenset({"build_troubleshoot", "jenkins_log"})


def _is_log_question(question: str, intent: dict | None = None) -> bool:
    data = intent if isinstance(intent, dict) else {}
    name = str(data.get("intent") or "").strip()
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    if name == "build" and str(slots.get("action") or "").strip().lower() == "log":
        return True
    if name in _BUILD_LOG_INTENTS:
        return True
    if name and name not in ("action", "general", "build"):
        return False
    # 阈值 0.62：短应答句（「确认」「执行」「确定」）在 0.55~0.61 区间会擦到
    # build_log 的 yes 示例，于是把最近一次构建的整段控制台日志当成答案发出去
    # （2026-12-15 私聊事故：「确认」→ Jenkins #2951 日志）。真正的日志问法
    # （「看下构建日志」「昨天那次构建怎么挂的」）都在 0.65 以上。
    return classify(_ask_text(question), "build_log", min_score=0.62,
                    default="no").label == "yes"


async def maybe_answer_pipeline_log(question: str,
                                    intent: dict | None = None) -> str | None:
    """贴 Jenkins 链接或问「为什么失败/看下日志」：确定性读取控制台日志，避免模型编造"""
    if not JENKINS_ENABLED:
        return None
    m = JENKINS_BUILD_URL_RE.search(question or "")
    if not m and not _is_log_question(question, intent):
        return None
    ref = m.group(0) if m else ""
    print(f"[JENKINS] 读取控制台日志: {ref or '最近一次'}")
    return await _jenkins_log_answer(ref)


async def maybe_answer_pipeline_status(question: str) -> str | None:
    """用 Jenkins 最新构建状态回答「测试环境/构建状态/谁构建的」，避免模型编「没有接口」"""
    if not JENKINS_ENABLED or not _is_status_question(question):
        return None
    info = await _jenkins_api_json(_jenkins_job_api())
    if not info:
        return None
    last = info.get("lastBuild") or {}
    number = last.get("number")
    if info.get("inQueue"):
        return f"⏳ Jenkins 有构建在排队等待开始。\n[打开 Jenkins]({JENKINS_JOB_URL})"
    if last.get("building"):
        started = ""
        if last.get("timestamp"):
            minutes = max(0, int(time.time() - last["timestamp"] / 1000) // 60)
            started = f"，已运行约 {minutes} 分钟"
        cause = await _jenkins_build_cause(last.get("url") or "")
        who = f"\n构建人：{cause}" if cause else ""
        return (f"⏳ 正在构建 #{number}{started}。{who}\n"
                f"[查看构建进度]({last.get('url') or JENKINS_JOB_URL})")
    if not number:
        return f"Jenkins 任务 `{JENKINS_JOB}` 还没有构建记录。\n[打开 Jenkins]({JENKINS_JOB_URL})"
    result = (last.get("result") or "UNKNOWN").upper()
    label = {
        "SUCCESS": "✅ 最近一次构建成功",
        "FAILURE": "❌ 最近一次构建失败",
        "ABORTED": "⚠️ 最近一次构建被取消",
        "UNSTABLE": "⚠️ 最近一次构建不稳定",
    }.get(result, f"最近一次构建结果：{result}")
    when = ""
    if last.get("timestamp"):
        when = f"（{datetime.fromtimestamp(last['timestamp'] / 1000).strftime('%m-%d %H:%M')}）"
    cause = await _jenkins_build_cause(last.get("url") or "")
    who = f"\n构建人：{cause}" if cause else ""
    tail = "\n需要重新构建的话，回复「构建」即可。" if result != "SUCCESS" else ""
    return (f"{label}：#{number}{when}{who}\n"
            f"`{GITLAB_BRANCH}` 分支当前没有正在运行的构建。{tail}\n"
            f"[查看构建详情]({last.get('url') or JENKINS_JOB_URL})")


def _build_prompt_text(n: int, branch: str | None = None) -> str:
    branch = branch or GITLAB_BRANCH
    job_url = _job_url_for_branch(branch)
    tip = ("回复「构建」我立即触发 Jenkins（也可以随时直接对我说「构建」）。" if JENKINS_ENABLED
           else "（未配置 Jenkins 账号，暂时只能手动构建）")
    return (f"🔧 检测到 `{branch}` 分支有 {n} 条新提交，需要自动构建吗？\n"
            f"{tip}\n"
            f"[打开 Jenkins 手动构建]({job_url})")


async def _ask_build(n: int, branch: str | None = None) -> None:
    branch = branch or GITLAB_BRANCH
    job_url = _job_url_for_branch(branch)
    # 正在构建/排队时不再问「要不要构建」，直接告知当前状态
    info = await _jenkins_api_json(_job_api_for_branch(branch))
    if info:
        last = info.get("lastBuild") or {}
        if last.get("building") or info.get("inQueue"):
            await _say(f"🔧 检测到 `{branch}` 分支有 {n} 条新提交；"
                       f"Jenkins 当前正在构建 #{last.get('number')}，这次不重复触发，构建结束后再试。\n"
                       f"[查看构建进度]({last.get('url') or job_url})")
            return
    if await _say(_build_prompt_text(n, branch)):
        pending_build_prompt["_"] = time.time()
        print(f"[JENKINS] 已询问是否构建（{branch}，{n} 条新提交）")


def _jenkins_headers() -> dict[str, str]:
    token = b64lib.b64encode(f"{JENKINS_USER}:{JENKINS_API_TOKEN}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


async def _jenkins_api_json(url: str) -> dict | None:
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(
                timeout=timeout) as session, \
                session.get(url, headers=_jenkins_headers()) as resp:
            if resp.status != 200:
                # 此前所有非 200 都静默返回 None，401（凭据失效）/403（权限）/
                # 404（job 名错）/500（服务端）无法区分，排查只能靠猜。
                tail = str(url).rsplit("/job/", 1)[-1][:80]
                print(f"[JENKINS] HTTP {resp.status}: {tail}")
                return None
            data = await resp.json(content_type=None)
            return data if isinstance(data, dict) else None
    except Exception as e:
        print(f"[JENKINS] 查询失败: {type(e).__name__}: {e}")
        return None


def _jenkins_job_api() -> str:
    job_path = urllib.parse.quote(JENKINS_JOB, safe="")
    return (f"{JENKINS_BASE_URL}/job/{job_path}/api/json"
            f"?tree=inQueue,lastBuild[number,building,result,url,timestamp,duration]")


def _extract_failure_reason(console: str) -> str:
    """从控制台日志里提取失败原因（错误行优先，否则取末尾几行）"""
    lines = [ln.strip() for ln in (console or "").splitlines() if ln.strip()]
    pattern = re.compile(
        r"(error|failed|failure|exception|npm ERR|not found|denied|失败|错误)", re.I)
    hits = [ln for ln in lines if pattern.search(ln)][-6:]
    picked = hits or lines[-8:]
    return "\n".join(picked)[:800]


async def _jenkins_console_tail(build_url: str) -> str:
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        url = build_url.rstrip("/") + "/consoleText"
        async with aiohttp.ClientSession(
                timeout=timeout) as session, \
                session.get(url, headers=_jenkins_headers()) as resp:
            if resp.status != 200:
                return ""
            text = await resp.text(errors="replace")
            return text[-30000:]
    except Exception as e:
        print(f"[JENKINS] 读取日志失败: {e}")
        return ""


def _is_exclusive_conflict(console: str) -> bool:
    """是否命中「排它任务」冲突（日志原文：当前为排它任务，请在其它任务执行完成后，再重试）"""
    return bool(re.search(r"排[它他]", console or ""))


def _jenkins_build_ref(ref: str = "") -> str:
    """构建引用 → 规范 build URL：支持控制台链接、构建号；空串返回空"""
    ref = (ref or "").strip()
    if not ref:
        return ""
    m = re.search(r"/job/([^/\s]+)/(\d+)", ref)
    if m:
        job = urllib.parse.quote(urllib.parse.unquote(m.group(1)), safe="")
        return f"{JENKINS_BASE_URL}/job/{job}/{m.group(2)}/"
    if ref.isdigit():
        job = urllib.parse.quote(JENKINS_JOB, safe="")
        return f"{JENKINS_BASE_URL}/job/{job}/{ref}/"
    return ""


async def _jenkins_log_answer(ref: str = "") -> str:
    """读取并整理控制台日志：默认最近一次构建"""
    build_url = _jenkins_build_ref(ref)
    if not build_url:
        info = await _jenkins_api_json(_jenkins_job_api()) or {}
        last = info.get("lastBuild") or {}
        if not last.get("url"):
            return f"暂时没有可读取的构建记录。\n[打开 Jenkins]({JENKINS_JOB_URL})"
        build_url = str(last["url"])
    console = await _jenkins_console_tail(build_url)
    if not console:
        return (f"没能读取控制台日志（可能还在运行、构建号不存在或权限不足）。\n"
                f"[打开日志]({build_url.rstrip('/')}/console)")
    info = await _jenkins_api_json(
        build_url.rstrip("/") + "/api/json?tree=number,building,result,duration") or {}
    number = info.get("number") or build_url.rstrip("/").rsplit("/", 1)[-1]
    state = "构建中" if info.get("building") else (info.get("result") or "未知")
    lines = [ln.rstrip() for ln in console.splitlines() if ln.strip()]
    tail = "\n".join(lines[-25:])[:1800]
    head = f"Jenkins #{number} 控制台日志（状态：{state}）"
    if _is_exclusive_conflict(console):
        head += (f"\n⚠️ 检测到排它任务冲突：其它任务执行完成后才能重试"
                 f"（自动重试等待 {JENKINS_RETRY_DELAY // 60} 分钟）")
    return f"{head}\n```\n{tail}\n```\n[查看完整日志]({build_url.rstrip('/')}/console)"


def _build_started_since(last_build: dict, queued_at: float) -> bool:
    """job 侧是否出现了本次排队之后的新构建。

    Jenkins 在构建开始后会删除队列项，继续轮询 queue URL 只会拿到 404/空对象。
    此时必须回看 job.lastBuild，否则会把「已经成功」误报成「排队超时」。
    """
    build = last_build or {}
    if not build.get("number"):
        return False
    try:
        started = float(build.get("timestamp") or 0) / 1000
    except (TypeError, ValueError):
        return False
    return started >= queued_at - 5


async def _watch_jenkins_build(queue_url: str, retry_left: int = JENKINS_RETRY_TIMES,
                               branch: str | None = None) -> None:
    """排队 → 开始 → 结束；完成后把结果发到群里，失败时附原因"""
    branch = branch or GITLAB_BRANCH
    job_url = _job_url_for_branch(branch)
    number, build_url = None, ""
    queued_at = time.time()
    deadline = queued_at + 600  # 排队最多等 10 分钟
    while time.time() < deadline:
        url = queue_url.rstrip("/") + "/api/json?tree=executable[number,url],cancelled,why"
        info = await _jenkins_api_json(url) or {}
        if info.get("cancelled"):
            await _say(f"⚠️ `{branch}` 分支构建在排队阶段被取消。\n[打开 Jenkins]({job_url})")
            _save_build_state(expect_after=0)
            return
        exe = info.get("executable") or {}
        if exe.get("number"):
            number, build_url = exe["number"], exe.get("url") or ""
            break
        # 队列项已被消费：构建其实已经开始/结束，结果由 _build_report_loop 兜底回传。
        # 这里直接退出，避免 10 分钟后发出「排队超时」的假警报。
        job_info = await _jenkins_api_json(_job_api_for_branch(branch)) or {}
        if _build_started_since(job_info.get("lastBuild") or {}, queued_at):
            print(f"[JENKINS] 队列项已消失但 job 侧已有新构建，跳过排队超时误报")
            return
        await asyncio.sleep(5)
    if not number:
        await _say(f"⌛ `{branch}` 分支构建排队超时（10 分钟未开始），请到 Jenkins 查看：{job_url}")
        return

    deadline = time.time() + BUILD_MONITOR_TIMEOUT
    while time.time() < deadline:
        url = build_url.rstrip("/") + "/api/json?tree=building,result,duration,url"
        info = await _jenkins_api_json(url) or {}
        if info and not info.get("building"):
            result = info.get("result") or "UNKNOWN"
            duration = int((info.get("duration") or 0) / 1000)
            build_url = info.get("url") or build_url
            if result == "SUCCESS":
                sent = await _say(f"✅ `{branch}` 分支 Jenkins 构建 #{number} 成功（耗时 {duration}s）\n"
                                  f"[查看构建]({build_url})")
                if sent:
                    _save_build_state(last_reported=number, expect_after=0)
            else:
                console = await _jenkins_console_tail(build_url)
                if _is_exclusive_conflict(console) and retry_left > 0:
                    wait_min = max(1, JENKINS_RETRY_DELAY // 60)
                    print(f"[JENKINS] #{number} 排它冲突，{wait_min} 分钟后自动重试")
                    await _say(f"🔁 构建 #{number} 遇到排它任务（其它任务正在执行），"
                               f"{wait_min} 分钟后自动重试一次。\n"
                               f"[查看本次日志]({build_url.rstrip('/')}/console)")
                    await asyncio.sleep(JENKINS_RETRY_DELAY)
                    ok, msg = await trigger_jenkins_build(retry_left=retry_left - 1, branch=branch)
                    await _say(msg)
                    return
                reason = _extract_failure_reason(console)
                detail = f"\n可能原因：\n{reason}" if reason else ""
                sent = await _say(f"❌ `{branch}` 分支 Jenkins 构建 #{number} 失败（{result}，耗时 {duration}s）"
                                  f"{detail}\n[查看完整日志]({build_url.rstrip('/')}/console)")
                if sent:
                    _save_build_state(last_reported=number, expect_after=0)
            return
        await asyncio.sleep(15)
    await _say(f"⌛ `{branch}` 分支构建 #{number} 超过 {BUILD_MONITOR_TIMEOUT // 60} 分钟仍未结束，"
               f"请到 Jenkins 查看：{build_url or job_url}")


async def _build_report_loop() -> None:
    """兜底回传：watcher 丢失或进程重启时，按 lastBuild 补发最近一次构建结果"""
    while True:
        try:
            state = _load_build_state()
            expect = float(state.get("expect_after") or 0)
            if expect:
                info = await _jenkins_api_json(_jenkins_job_api()) or {}
                last = info.get("lastBuild") or {}
                number = last.get("number")
                ts = float(last.get("timestamp") or 0) / 1000
                if (number and not last.get("building") and ts >= expect - 5
                        and number != state.get("last_reported")):
                    result = last.get("result") or "UNKNOWN"
                    build_url = last.get("url") or JENKINS_JOB_URL
                    duration = int((last.get("duration") or 0) / 1000)
                    if result == "SUCCESS":
                        sent = await _say(f"✅ Jenkins 构建 #{number} 成功（耗时 {duration}s）\n"
                                          f"[查看构建]({build_url})")
                    else:
                        console = await _jenkins_console_tail(build_url)
                        reason = _extract_failure_reason(console)
                        detail = f"\n可能原因：\n{reason}" if reason else ""
                        sent = await _say(f"❌ Jenkins 构建 #{number} 失败（{result}，耗时 {duration}s）"
                                          f"{detail}\n[查看完整日志]({build_url.rstrip('/')}/console)")
                    print(f"[JENKINS] 兜底回传 #{number} result={result} sent={sent}")
                    if sent:
                        _save_build_state(last_reported=number, expect_after=0)
        except Exception as e:
            print(f"[JENKINS] 兜底回传异常: {e}")
        await asyncio.sleep(30)


async def _queue_job(job_url: str, parameters: dict | None = None) -> tuple[bool, str]:
    """成功时返回队列地址，失败时返回错误信息。"""
    headers = _jenkins_headers()
    endpoint = "/buildWithParameters" if parameters else "/build"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
            try:
                async with session.get(f"{JENKINS_BASE_URL}/crumbIssuer/api/json",
                                       headers=headers) as resp:
                    if resp.status == 200:
                        crumb = await resp.json(content_type=None)
                        headers[crumb.get("crumbRequestField", "Jenkins-Crumb")] = crumb.get("crumb", "")
            except Exception:
                pass  # 未开启 CSRF 保护时没有 crumb
            async with session.post(job_url + endpoint, headers=headers, data=parameters,
                                    allow_redirects=False) as resp:
                if resp.status in (200, 201):
                    location = resp.headers.get("Location", "")
                    return True, urllib.parse.urljoin(JENKINS_BASE_URL + "/", location) if location else ""
                return False, f"触发失败（HTTP {resp.status}）：{(await resp.text())[:160]}"
    except (TimeoutError, aiohttp.ClientError) as exc:
        return False, f"触发 Jenkins 异常：{exc}"


async def trigger_branch_build(source: str, target: str) -> str:
    """使用管理员配置的专用任务；分支名仅作为表单值。"""
    key = "JENKINS_MERGE_JOB" if source else "JENKINS_DEV_JOB"
    job = os.getenv(key, "").strip("/")
    if not job or not JENKINS_ENABLED:
        return f"未执行：请配置 {key} 和 Jenkins 访问凭据。"
    if job == JENKINS_JOB:
        return f"未执行：{key} 需要指向独立的流水线。"
    params = None
    if source:
        src = os.getenv("JENKINS_SOURCE_BRANCH_PARAM", "").strip()
        dst = os.getenv("JENKINS_TARGET_BRANCH_PARAM", "").strip()
        if not src or not dst or src == dst:
            return "未执行：请配置流水线的来源分支和目标分支参数名。"
        params = {src: source, dst: target}
    path = "/job/".join(urllib.parse.quote(part, safe="") for part in job.split("/"))
    url = f"{JENKINS_BASE_URL}/job/{path}"
    ok, message = await _queue_job(url, params)
    if not ok:
        return message
    return f"已提交 Jenkins 任务 `{job}`（{source + ' → ' if source else ''}{target}）。[查看进度]({message or url})"


async def trigger_jenkins_build(retry_left: int = JENKINS_RETRY_TIMES,
                                branch: str | None = None) -> tuple[bool, str]:
    """触发 Jenkins 构建：按分支选 test/dev 任务；正在构建/排队时不重复触发。"""
    branch = branch or GITLAB_BRANCH
    job = _job_for_branch(branch)
    job_url = _job_url_for_branch(branch)
    if not JENKINS_ENABLED:
        return False, ("还没有配置 Jenkins 账号（JENKINS_USER / JENKINS_API_TOKEN），"
                       f"请先手动构建：{job_url}")
    job_path = urllib.parse.quote(job, safe="")
    info = await _jenkins_api_json(_job_api_for_branch(branch))
    if info:
        last = info.get("lastBuild") or {}
        if last.get("building"):
            return False, (f"⏳ `{branch}` 分支 Jenkins 当前正在构建 #{last.get('number')}，这次不重复触发。\n"
                           f"[查看构建进度]({last.get('url') or job_url})")
        if info.get("inQueue"):
            return False, ("⏳ `{branch}` 分支已有构建在排队等待，这次不重复触发。\n"
                           f"[打开 Jenkins]({job_url})")
    ok, message = await _queue_job(f"{JENKINS_BASE_URL}/job/{job_path}")
    if not ok:
        return False, f"{message}\n可以手动构建：{job_url}"
    watcher_key = f"{branch}:{job}"
    if message:
        BUILD_WATCHERS[watcher_key] = asyncio.create_task(
            _watch_jenkins_build(message, retry_left, branch))
    _save_build_state(expect_after=time.time())
    return True, (f"✅ 已触发 `{branch}` 分支 Jenkins 构建：`{job}`\n"
                  f"构建结束后我会把结果发到群里。\n[查看构建进度]({job_url})")



def _is_merge_commit(commit: dict) -> bool:
    """日报只统计实质性提交：分支合并/MR 合并不算一次独立工作。"""
    c = commit or {}
    parents = c.get("parent_ids")
    if isinstance(parents, list) and len(parents) > 1:
        return True
    title = str(c.get("title") or "").strip().replace("\n", " ")
    return bool(_MERGE_TITLE_RE.match(title))


def _render_daily_report(day: str, commits: list[dict]) -> str:
    commits = [c for c in commits if not _is_merge_commit(c)]
    if not commits:
        return (f"### 📊 测试分支工作日报 · {day}\n\n"
                f"今天 `{GITLAB_BRANCH}` 分支暂无实质性提交，大家辛苦了～")
    by_author: dict[str, list[dict]] = {}
    for c in commits:
        by_author.setdefault((c.get("author_name") or "未知").strip(), []).append(c)
    lines = [
        f"### 📊 测试分支工作日报 · {day}",
        f"今天 `{GITLAB_BRANCH}` 分支共 **{len(commits)} 次提交**，"
        f"来自 **{len(by_author)} 位同事**。",
    ]
    for name, items in sorted(by_author.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"\n**{name}**（{len(items)} 次）")
        lines.extend(_commit_line(c) for c in items[:8])
        if len(items) > 8:
            lines.append(f"- …还有 {len(items) - 8} 次")
    lines.append("\n感谢大家的付出，明天继续加油！💪")
    return "\n".join(lines)


async def _maybe_daily_report(state: dict) -> None:
    now = datetime.now()
    try:
        hh, mm = (int(x) for x in DAILY_REPORT_AT.split(":")[:2])
    except ValueError:
        hh, mm = 18, 0
    if (now.hour, now.minute) < (hh, mm) or state.get("last_report") == now.strftime("%Y-%m-%d"):
        return
    today = now.strftime("%Y-%m-%d")
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone().isoformat()
    commits = await _gitlab_commits(since_iso=start, per_page=100)
    if commits is None:
        return
    ordered = sorted(commits, key=lambda c: c.get("created_at") or "")
    if await _say(_render_daily_report(today, ordered)):
        state["last_report"] = today
        _save_gitlab_state(state)
        print(f"[GITLAB] {today} 工作日报已发送（已过滤分支合并记录）")


def _branch_state(state: dict, branch: str) -> dict:
    """按分支保存已见提交；test 分支沿用旧的顶层 seen/initialized 字段。"""
    branches = state.setdefault("branches", {})
    bs = branches.get(branch)
    if not isinstance(bs, dict):
        bs = {"seen": list(state.get("seen") or []) if branch == GITLAB_BRANCH else [],
              "initialized": bool(state.get("initialized")) if branch == GITLAB_BRANCH else False}
        branches[branch] = bs
    return bs


async def _maybe_auto_build_admin(commits: list[dict], branch: str) -> bool:
    """管理员提交直接构建；已处理（含因忙碌跳过）时返回 True，不再问是否构建。"""
    if not JENKINS_ENABLED or not any(_is_admin_commit(c) for c in commits):
        return False
    ok, msg = await trigger_jenkins_build(branch=branch)
    if ok:
        await _say(f"👮 检测到管理员提交，已自动触发 `{branch}` 分支构建，无需回复「构建」。\n{msg}")
    else:
        await _say(f"👮 检测到管理员提交，但 `{branch}` 分支自动构建未执行：\n{msg}")
    print(f"[JENKINS] 管理员提交自动构建分支={branch}，结果={'成功' if ok else '未执行'}")
    return True


async def _gitlab_tick(state: dict) -> None:
    """轮询各监听分支：首次记基线，之后播报新提交；管理员提交直接构建。"""
    for branch in GITLAB_WATCH_BRANCHES:
        commits = await _gitlab_commits(branch=branch)
        if commits is None:
            continue
        ordered = sorted(commits, key=lambda c: c.get("created_at") or "")
        bs = _branch_state(state, branch)
        if not bs.get("initialized"):
            bs["seen"] = [c["id"] for c in ordered][-200:]
            bs["initialized"] = True
            if branch == GITLAB_BRANCH:
                state["seen"] = list(bs["seen"])
                state["initialized"] = True
            _save_gitlab_state(state)
            print(f"[GITLAB] {branch} 首次启动，记录 {len(ordered)} 条历史提交为基线")
            continue
        seen = set(bs.get("seen") or [])
        new = [c for c in ordered if c.get("id") not in seen]
        if new:
            await _announce_new_commits(new, branch)
            bs["seen"] = (list(bs.get("seen") or []) + [c["id"] for c in new])[-200:]
            if branch == GITLAB_BRANCH:
                state["seen"] = list(bs["seen"])
            _save_gitlab_state(state)
            print(f"[GITLAB] {branch} 播报 {len(new)} 次新提交")
            if not await _maybe_auto_build_admin(new, branch):
                await _ask_build(len(new), branch)
    await _maybe_daily_report(state)


async def gitlab_watch_loop() -> None:
    state = _load_gitlab_state()
    print(f"[GITLAB] 提交播报已启动：{GITLAB_PROJECT}@{'/'.join(GITLAB_WATCH_BRANCHES)}，"
          f"轮询 {GITLAB_POLL_SECONDS}s，日报 {DAILY_REPORT_AT}")
    while True:
        try:
            await _gitlab_tick(state)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[GITLAB] 轮询异常: {e}")
        await asyncio.sleep(GITLAB_POLL_SECONDS)
