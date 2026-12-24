# -*- coding: utf-8 -*-
"""可插拔快路径策略。

每个 Policy 负责两件事：
1. match() 判定是否命中，并产出 TaskSpec；
2. handle() 按 TaskSpec 执行，不做副作用外的路由判断。

后续新增 badcase 应新增 policy + golden case，而不是往主链路继续插 if。
"""
from __future__ import annotations

import inspect
import re

from app.agent_core.spec import TaskSpec

def _model_disagrees(ctx: dict, allowed_intents: set[str]) -> bool:
    """模型意图可用时语义优先；正则只作为候选/兜底，不覆盖模型结论。"""
    semantic = ctx.get("semantic")
    return bool(semantic and semantic.is_model and semantic.intent not in allowed_intents)


class Policy:
    name = "base"

    def match(self, question: str, ctx: dict) -> TaskSpec | None:  # pragma: no cover
        return None

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:  # pragma: no cover
        return None


class RoleplayComparePolicy(Policy):
    name = "roleplay_compare"
    intent = "chitchat"
    description = "趣味角色扮演与 AI 对比，按用户设定临时生成，不进事实门禁"

    def __init__(self, deps):
        self.deps = deps

    def match(self, question: str, ctx: dict) -> TaskSpec | None:
        if _model_disagrees(ctx, {"chitchat", "general"}):
            return None
        ask = self.deps._ask_text(question) or ""
        semantic = ctx.get("semantic")
        # 唯一门禁：只信模型结构化信号（取证计划 / content_need / 置信度），
        # 不用语义相似度兜底去猜「是不是角色扮演」；模型给了取证需求或置信不足时
        # 一律交回证据链路，roleplay 只允许纯虚构类比（2026-12-23 两起编造事故）。
        if semantic is not None and semantic.is_model:
            if getattr(semantic, "plan", None) or semantic.confidence < 0.8:
                return None
            slots = getattr(semantic, "slots", {}) or {}
            if str(slots.get("content_need") or "").strip().lower() in (
                    "summary", "transcript", "creative"):
                return None
        if not self.deps._ROLEPLAY_COMPARE_RE.search(ask):
            return None
        return TaskSpec(
            intent="roleplay",
            question=question,
            completion_condition="趣味回答，不进入人员事实门禁",
            forbidden_actions=["person_fact_gate"],
        )

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:
        answer_fn = getattr(self.deps, "answer_roleplay_compare", None)
        if answer_fn is not None:
            result = answer_fn(spec.question)
            if inspect.isawaitable(result):
                result = await result
            return result
        return self.deps.maybe_answer_roleplay_compare(spec.question)


class BatchAvatarPolicy(Policy):
    name = "batch_avatar"
    intent = "image_batch"
    description = "按成员批量生成头像，逐张回执后汇总"

    def __init__(self, deps):
        self.deps = deps

    def match(self, question: str, ctx: dict) -> TaskSpec | None:
        semantic = ctx.get("semantic")
        if not semantic or not semantic.is_model or semantic.intent != "image_batch":
            return None
        return TaskSpec(
            intent="batch_avatar", question=question,
            completion_condition="每位成员头像由模型给出提示词，逐张回执后汇总",
            forbidden_actions=["single_image_only"],
        )

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:
        return await self.deps.maybe_answer_batch_avatar(
            ctx["chat_id"], ctx["sender"], spec.question)


class OtherBotModelPolicy(Policy):
    name = "other_bot_model"
    intent = "general"
    description = "他人模型配置固定话术，不臆测内部信息"

    def __init__(self, deps):
        self.deps = deps

    def match(self, question: str, ctx: dict) -> TaskSpec | None:
        if _model_disagrees(ctx, {"knowledge", "general", "chitchat"}):
            return None
        ask = self.deps._ask_text(question) or ""
        if not self.deps._OTHER_BOT_MODEL_RE.search(ask):
            return None
        return TaskSpec(
            intent="other_bot_model", question=question,
            completion_condition="不编造他人内部信息，引导问对方本人",
            forbidden_actions=["fabricate_other_bot_config"],
        )

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:
        return self.deps.maybe_answer_other_bot_model(spec.question)


class V2BuildPolicy(Policy):
    name = "build_troubleshoot"
    intent = "action"
    description = "昨天失败构建定位、日志证据、条件私聊与提交补充"

    def __init__(self, deps):
        self.deps = deps

    def match(self, question: str, ctx: dict) -> TaskSpec | None:
        if not self.deps.V2_TASK_FLOW_ENABLED:
            return None
        if _model_disagrees(ctx, {"action", "general", "knowledge"}):
            return None
        ask = self.deps._ask_text(question) or ""
        state, turn = self.deps.v2_task_store.resolve_turn(
            ctx["chat_id"], ctx["user_id"], ask)
        start_hit = bool(self.deps.V2_START_RE.search(ask)) and bool(
            re.search(r"(私聊|依赖|日志)", ask))
        follow_hit = (bool(self.deps.V2_FOLLOW_RE.search(ask)) and turn == "followup"
                      and state is not None and state.category == "build_troubleshoot")
        if not (start_hit or follow_hit):
            return None
        return TaskSpec(
            intent="build_troubleshoot",
            question=question,
            object_ref=dict((state.selected_object if state else {}) or {}),
            constraints={
                "dm_if_dependency": bool(re.search(r"(私聊我|私聊给我|私信我)", ask)),
                "group_log_forbidden": bool(re.search(
                    r"(别|不要|不).{0,8}(日志|原文).{0,8}发.{0,4}群", ask)),
            },
            evidence_required=["jenkins_builds", "jenkins_log"],
            completion_condition="按证据决定是否私聊，按回执判定投递",
            forbidden_actions=["send_group_message", "claim_sent_without_receipt"],
        )

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:
        return await self.deps.maybe_handle_v2_build_task(
            ctx["chat_id"], ctx["sender"], ctx["sender_id"],
            spec.question, ctx["admin"])


class ChatRankPolicy(Policy):
    name = "chat_ranking"
    intent = "general"
    description = "群聊被提及人确定性统计，排除成员并标注抽样范围"

    def __init__(self, deps):
        self.deps = deps

    def match(self, question: str, ctx: dict) -> TaskSpec | None:
        if _model_disagrees(ctx, {"chat_ranking", "general", "knowledge",
                                  "role_members", "dept_members", "action"}):
            return None
        ask = self.deps._ask_text(question) or ""
        if self.deps.CHAT_CORRECTION_RE.search(ask):
            history = self.deps.histories.get((ctx["chat_id"], ctx["sender"]))
            if not history:
                return None
            last_question = str(history[-1][0] or "")
            if not self.deps.MENTION_QUESTION_RE.search(last_question):
                return None
            hint = self.deps.extract_correction_hint(ask)
            return TaskSpec(
                intent="chat_ranking", question=question,
                object_ref={"type": "chat", "hint": hint},
                constraints={"sampled_only": True},
                evidence_required=["contacts", "search_chat"],
                completion_condition="标注抽样范围，排除群成员",
                forbidden_actions=["full_corpus_claim"],
            )
        if not self.deps.MENTION_QUESTION_RE.search(ask):
            return None
        return TaskSpec(
            intent="chat_ranking", question=question,
            constraints={"sampled_only": True},
            evidence_required=["contacts", "search_chat"],
            completion_condition="标注抽样范围，排除群成员",
            forbidden_actions=["full_corpus_claim"],
        )

    async def handle(self, spec: TaskSpec, ctx: dict) -> str | None:
        return await self.deps.maybe_answer_mentioned_outsider(
            ctx["chat_id"], ctx["sender"], spec.question)
