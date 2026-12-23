# -*- coding: utf-8 -*-
"""快路径能力边界判断：每条快路径「要不要执行这一步」的唯一实现处。

I5「快路径不越权」的落地方式（docs/ARCHITECTURE_REVIEW.md 病灶 D）：

- **唯一调用点**是 `app.agent_core.fast_path.model_allows_fast_path`；
  本模块里的每个 guard 只被它调用，别处不许直接 import 这些函数做二次裁决。
- **handler 只负责「怎么执行」**：不再自带正则/槽位二次裁决。
  本轮之前散在 handler 里的判据全部搬到这里，条件与位置保持等价，
  避免「同一个判断有两处副本」（AGENTS.md §3.1 禁止事项）。

guard 只读三样东西，全部是结构化输入或原文：
  · intent 决策（intent 名 + slots）——模型给出的结构化语义；
  · scope（org / group / external）——本轮问题范围；
  · question 原文——只在「固定命令」「职位形态」这类确定性特征上才读。

模块只依赖 `app.agent_core.common.text`（引用块口径）与
`app.agent_core.semantic_labels`（示例相似度），不 import runtime / reply_bot，
因此可以被门禁层安全引用（无循环依赖）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.agent_core.common.text import ask_text
from app.agent_core.common.words import ASSISTANT_TITLE_PATTERN, LEADER_TITLE_PATTERN
from app.agent_core.semantic_labels import classify


@dataclass(frozen=True)
class FastPathContext:
    """门禁裁决输入（只读快照）。"""

    intent: dict = field(default_factory=dict)
    scope: str = ""
    question: str = ""

    @property
    def slots(self) -> dict:
        data = self.intent.get("slots") if isinstance(self.intent, dict) else None
        return data if isinstance(data, dict) else {}

    @property
    def ask(self) -> str:
        """本轮真实诉求（引用块已剥掉）。"""
        return ask_text(self.question)


# ══ product_link：产品链接/蓝湖/设计稿 ═════════════════════════════════
# 「是不是在问产品链接」是准入判断（能不能执行），
# 「从链接里解析出哪个产品、是不是要新增」是执行细节，留在 handler。
_PRODUCT_LINK_Q_RE = re.compile(r"(蓝湖|lanhu|产品链接|设计稿|原型)", re.I)


def guard_product_link(ctx: FastPathContext) -> bool:
    """只有确实在问产品链接时才走确定性查询。"""
    return bool(_PRODUCT_LINK_Q_RE.search(str(ctx.question or "")))


# ══ group_owner：群主是谁 ══════════════════════════════════════════════
def guard_group_owner(ctx: FastPathContext) -> bool:
    """只答「群主是谁」；其它人名问法走通用查人链路。"""
    slots = ctx.slots
    return str(slots.get("target") or slots.get("target_ref") or "").strip() == "群主"


# ══ unspoken：谁没发言 ════════════════════════════════════════════════
def guard_unspoken(ctx: FastPathContext) -> bool:
    """统计类快路径必须有结构化槽位（时间口径），没有就不猜。"""
    return bool(ctx.slots)


# ══ whole_org：全集团人数 ═════════════════════════════════════════════
def guard_whole_org(ctx: FastPathContext) -> bool:
    """需要类别槽位（统计什么）且范围是全集团。"""
    if not ctx.slots:
        return False
    if not str(ctx.slots.get("category") or "").strip():
        return False
    scope = str(ctx.scope or "").strip().lower()
    if scope and scope != "org":
        return False
    return True


# ══ redpacket：红包记录 ═══════════════════════════════════════════════
def guard_redpacket(ctx: FastPathContext) -> bool:
    """统计类快路径必须有结构化槽位（时间口径），没有就不猜。"""
    return bool(ctx.slots)


# ══ top_leader：最高负责人是谁 ═════════════════════════════════════════
# 「问的是不是一把手」「问的是不是具体岗位（助理/副职）」「问法形态」
# 都是准入判断：不是这些问题就别用确定性查人抢答。
# 一把手/副职的词表来自 app.agent_core.common.words（唯一定义处）。
TOP_LEADER_Q_RE = re.compile(LEADER_TITLE_PATTERN)
# 助理/副职问的是具体岗位，不是一把手
_TOP_LEADER_ASSIST_RE = re.compile(ASSISTANT_TITLE_PATTERN)
# 问法形态：必须是「问某人 / 某职位是什么」
_TOP_LEADER_WHO_RE = re.compile(r"(是谁|谁|哪位|姓名|职务|叫什么|什么职位|干什么|负责人)")


def guard_top_leader(ctx: FastPathContext) -> bool:
    """「公司最大的领导/一把手/董事长是谁」才走确定性查人。"""
    ask = ctx.ask
    if not ask or not TOP_LEADER_Q_RE.search(ask):
        return False
    if _TOP_LEADER_ASSIST_RE.search(ask):
        return False
    if not _TOP_LEADER_WHO_RE.search(ask):
        return False
    slots = ctx.slots
    if not slots:
        return False
    if slots.get("target_type") == "dept" or slots.get("dept"):
        return False
    return True


# ══ build：构建固定命令 ═══════════════════════════════════════════════
# 构建是固定命令：规则层能可靠识别，因此允许不可信来源触发。
# 正则放在这里是因为门禁要用；工具层（trigger_build）复用同一份解析，
# 不允许再写第二份构建正则。
BUILD_REQUEST_RE = re.compile(
    r"^\s*(?:(?:请|麻烦|帮我|帮忙|给我|再|直接)\s*)*"
    r"(?:自动构建|触发构建|开始构建|去构建|跑构建|重新构建|构建|build)"
    r"\s*(?:一下|下|一次|吧|呢|测试环境|test)?\s*[!！。.\s]*$", re.I)
BRANCH_BUILD_RE = re.compile(
    r"^(?:请|麻烦|帮我|帮忙|给我)?\s*([A-Za-z0-9_./-]+)\s*>\s*([A-Za-z0-9_./-]+)"
    r"\s*(?:构建|build)?\s*[!！。.]?$", re.I)
DEV_BUILD_RE = re.compile(r"^(?:请|麻烦|帮我|帮忙)?\s*dev\s*(?:构建|build)\s*[!！。.]?$", re.I)


def is_build_request(text: str) -> bool:
    """是不是一条明确的构建命令。

    引用回复会被拼成「[引用消息] 原文...\n构建」多行文本，
    只看最后一行，否则整段匹配必然失败，退化到 LLM 规划后误调 search_web。
    """
    return bool(BUILD_REQUEST_RE.match(ask_text(text)))


def requested_build_branches(question: str) -> tuple[str, str] | None:
    """分支构建命令解析（`feature/x>dev` / `dev 构建`）。"""
    ask = ask_text(question)
    match = BRANCH_BUILD_RE.fullmatch(ask)
    if match:
        return match.group(1), match.group(2)
    if DEV_BUILD_RE.fullmatch(ask):
        return "", "dev"
    return None


def guard_build(ctx: FastPathContext) -> bool:
    """只有明确的构建命令才触发构建（避免「怎么实现构建」被当成构建请求）。"""
    question = str(ctx.question or "")
    if not question:
        return False
    return bool(is_build_request(question) or requested_build_branches(question))


# ══ pipeline_log / pipeline_status：Jenkins 只读查询 ═══════════════════
JENKINS_BUILD_URL_RE = re.compile(
    r"https?://[^\s]*?/job/[^/\s]+/\d+/?(?:console/?)?", re.I)
# 「test 环境现在什么状态」「构建跑得怎么样」：直接用 Jenkins 状态回答
ENV_STATUS_RE = re.compile(
    r"(?:test|测试|测试服)\s*(?:环境|服务器|站点|服)?\s*(?:现在|当前|目前)?\s*"
    r"(?:什么|啥|怎么样|如何)?\s*(?:状态|情况|正常吗|能用吗|可用吗|挂了没|起来了吗)", re.I)
PIPELINE_STATUS_RE = re.compile(
    r"(?:构建|流水线|部署|jenkins)\s*(?:状态|进度|结果|成功了吗|失败了吗|跑到哪|怎么样了)"
    r"|(?:是)?谁\s*(?:构建|触发|跑的|发起的)", re.I)

# 构建排障：模型已给出 build_troubleshoot/jenkins_log 时直接采信；
# 只有在模型只给 action/general 时，才用示例语义相似度兜底。
# 不再枚举「日志/控制台/报错/为什么失败」——换种说法就漏，是典型假智能。
_BUILD_LOG_INTENTS = frozenset({"build_troubleshoot", "jenkins_log"})


def is_status_question(text: str) -> bool:
    """是不是在问构建/环境状态。"""
    ask = ask_text(text)
    return bool(ask and (ENV_STATUS_RE.search(ask) or PIPELINE_STATUS_RE.search(ask)))


def is_log_question(question: str, intent: dict | None = None) -> bool:
    """是不是在问构建日志（模型优先，示例相似度兜底）。"""
    data: dict[str, Any] = intent if isinstance(intent, dict) else {}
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
    return classify(ask_text(question), "build_log", min_score=0.62,
                    default="no").label == "yes"


def guard_pipeline_log(ctx: FastPathContext) -> bool:
    """贴 Jenkins 链接，或在问构建日志。"""
    question = str(ctx.question or "")
    if JENKINS_BUILD_URL_RE.search(question):
        return True
    return is_log_question(question, ctx.intent)


def guard_pipeline_status(ctx: FastPathContext) -> bool:
    """在问构建/环境状态。"""
    return is_status_question(str(ctx.question or ""))
