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
from app.agent_core.semantic_labels import classify


def _semantic_yes(question: str, label_set: str, *, min_score: float = 0.45) -> bool:
    """问法形态统一由示例语义判定（不再维护问法关键词正则）。"""
    return classify(str(question or ""), label_set,
                    min_score=min_score, default="no").label == "yes"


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
# 「是不是在索取产品链接」是准入判断（能不能执行），
# 「从链接里解析出哪个产品、是不是要新增」是执行细节，留在 handler。
# 问法语义由 semantic_labels("product_link_request") 统一判定：
# 索取链接（含管理员登记 URL）→ 放行；定义/实现类问题（「这个原型图是什么」
# 「蓝湖是什么」）→ 拒绝。


def is_product_link_request(question: str) -> bool:
    """是否在索取/登记产品链接（产品链接快路径与 handler 共用同一判定）。"""
    return _semantic_yes(question, "product_link_request", min_score=0.55)


def guard_product_link(ctx: FastPathContext) -> bool:
    """只有确实在索取/登记产品链接时才走确定性查询。"""
    return is_product_link_request(ctx.question)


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
# 这条快路径的 handler 只会算「总人数」；category 必须是受控值「人数」。
# 2026-12-28 t8491f9f5：模型把「全公司姓名笔画最多/最少」判成 whole_org 并填
# category=姓名笔画，旧 guard 只看 category 非空就放行，handler 直接答成总人数（I5）。
WHOLE_ORG_COUNT_CATEGORY = "人数"


def guard_whole_org(ctx: FastPathContext) -> bool:
    """只放行「全集团/全公司总人数」：category 固定为「人数」且范围是全集团。"""
    if not ctx.slots:
        return False
    if str(ctx.slots.get("category") or "").strip() != WHOLE_ORG_COUNT_CATEGORY:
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
# 问法形态由 semantic_labels("top_leader_question") 判定（一把手/副职/问人）。
def is_top_leader_question(text: str) -> bool:
    return _semantic_yes(ask_text(text), "top_leader_question")


def guard_top_leader(ctx: FastPathContext) -> bool:
    """「公司最大的领导/一把手/董事长是谁」才走确定性查人。"""
    ask = ctx.ask
    if not ask or not is_top_leader_question(ask):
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
# 「test 环境现在什么状态」「构建跑得怎么样」：直接用 Jenkins 状态回答。
# 状态问法形态由 semantic_labels("pipeline_status_question") 判定（不再维护正则）。

# 构建日志/状态：模型给「是不是构建问题」，问法形态给「是日志还是状态」。
# 2026-12-23 实测（真实模型跑 18 条边界问题 + 量相似度分数）：
#   · 构建域的问题（日志/排障/状态/触发命令/Jenkins 链接）模型**一律给 build**（11/11）；
#   · 定义型问题（「jenkins 是什么」「构建怎么配置」「怎么实现构建」「jenkins 是干什么的」）
#     模型给 general/knowledge，**从不**给 build；
#   · 但模型**分不出**日志/状态——两类问题的 slots.action 都是 query（偶尔 view/log）；
#   · 示例相似度**也**分不出——状态问法 0.69~0.86、日志问法 0.65~0.98，互相重叠
#     （「这次构建成功了吗」0.86 高于「昨天那次构建怎么挂的」0.655）；
#   · 而且相似度会把定义型问题算成日志（「jenkins 是什么」0.688、「构建怎么配置」0.662、
#     「怎么实现构建」0.669，都 ≥ 兜底阈值 0.62）。
# 所以分工是：模型把范围收到「构建问题」（general/action = 模型没认出来，不许抢答），
# 剩下「日志 vs 状态」由受控问法形态判（semantic_labels: pipeline_status_question）；
# 日志侧的**召回**仍由示例相似度负责
# （tests/test_real_intelligence.py 明写：日志问法不许用词表枚举，那是假智能）。
_BUILD_LOG_INTENTS = frozenset({"build_troubleshoot", "jenkins_log"})
#: 模型必须把这句话认成「构建问题」才允许走构建类快路径。
#: general/action 表示模型没认出构建域（实测：定义型问题一律落在这里），
#: 此时不许用示例相似度抢答，否则「jenkins 是什么」会被答成一段控制台日志（I5）。
_BUILD_DOMAIN_INTENTS = frozenset({"build"}) | _BUILD_LOG_INTENTS


def is_status_question(text: str) -> bool:
    """是不是在问构建/环境状态（示例语义判定，不再枚举状态问法词）。"""
    ask = ask_text(text)
    return bool(ask) and _semantic_yes(ask, "pipeline_status_question")


def is_log_question(question: str, intent: dict | None = None) -> bool:
    """是不是在问构建日志（模型结构化信号 → 问法形态 → 示例语义召回）。

    判据顺序（docs/PITFALLS.md「模型结构化信号 → 示例语义 → 默认值」）：

    1. 模型直给的日志信号（intent=build_troubleshoot/jenkins_log、build+action=log）
       → 采信，不再让措辞左右判断；
    2. 模型**没把这句话认成构建问题**（general/action/knowledge…）→ 不抢答：
       相似度会把定义型问题算成日志（「jenkins 是什么」0.688 ≥ 阈值 0.62，
       实测 model_allows_fast_path 原来全是 ALLOW），这是 I5 的越权；
    3. 状态问法（semantic_labels: pipeline_status_question）→ 归 pipeline_status，
       不算日志问法（「这次构建成功了吗」的相似度 0.86 比「昨天那次构建怎么挂的」
       0.655 还高，纯靠相似度必然答错）；
    4. 构建域内用示例相似度召回：阈值 0.62——短应答句（「确认」「执行」「确定」）
       在 0.55~0.61 区间会擦到 build_log 的 yes 示例，于是把最近一次构建的整段
       控制台日志当成答案发出去（2026-12-15 私聊事故：「确认」→ Jenkins #2951 日志）；
       真正的日志问法（「看下构建日志」「昨天那次构建怎么挂的」）都在 0.65 以上。
    """
    data: dict[str, Any] = intent if isinstance(intent, dict) else {}
    name = str(data.get("intent") or "").strip()
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    if name in _BUILD_LOG_INTENTS:
        return True
    if name == "build" and str(slots.get("action") or "").strip().lower() == "log":
        return True
    if name and name not in _BUILD_DOMAIN_INTENTS:
        # 模型没认出构建问题（general/action/knowledge…）→ 不许用相似度抢答。
        return False
    ask = ask_text(question)
    if is_status_question(ask):
        # 状态问法归 pipeline_status，不在日志快路径里抢答。
        return False
    return classify(ask, "build_log", min_score=0.62,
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


# ── 每条 guard 的判据来源（2026-12-23 审计登记）──────────────────────────
# 「快路径的准入判断由谁拍板」必须能一眼查清，不能靠读实现猜。
# 取值只有这四种，新增 guard 必须在登记里写明来源（黄金用例
# fast_path_guard_ownership 会校验登记完整、取值合法）：
#   model_slot      —— 只读模型结构化槽位（语义归模型）
#   fixed_command   —— 固定命令 / 协议特征（规则层可靠识别，允许）
#   question_form   —— 问法形态（示例语义判定这条快路径要的问法对不对，不用关键词正则）
#   degraded_approx —— 模型还分不清时的降级近似（必须写清是哪种近似）
GUARD_JUDGMENT_SOURCE: dict[str, tuple[str, ...]] = {
    "guard_product_link": ("question_form",),
    "guard_group_owner": ("model_slot",),
    "guard_unspoken": ("model_slot",),
    "guard_whole_org": ("model_slot",),
    "guard_redpacket": ("model_slot",),
    "guard_top_leader": ("question_form",),
    "guard_build": ("fixed_command",),
    # pipeline_log 三种判据各司其职（2026-12-23 实测定界）：
    #   model_slot      —— 模型认出构建域（intent=build / 排障 / action=log）
    #   question_form   —— 状态问法形态（pipeline_status_question 示例语义）否决
    #   degraded_approx —— 构建域内的示例相似度召回（模型分不出日志 vs 状态）
    "guard_pipeline_log": ("model_slot", "question_form", "degraded_approx"),
    "guard_pipeline_status": ("question_form",),
}

GUARD_JUDGMENT_KINDS = frozenset(
    {"model_slot", "fixed_command", "question_form", "degraded_approx"})
