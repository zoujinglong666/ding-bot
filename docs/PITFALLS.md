# 踩坑实录

> 本文记录本仓库真实发生过的事故与修复过程。每条按「现象 → 日志证据 → 根因 → 修法 → 黄金用例 → 教训」展开。
> 目的不是记住某个正则，而是记住**该判断应该由哪个阶段唯一保证**。
> 与 `AGENTS.md` 的不变量（I1~I5）和「禁止打补丁」原则配套阅读。

## 索引

| # | 日期 | 现象一句话 | 归属层 | 提交 |
|---|---|---|---|---|
| 1 | 12-08 | 红包抢答成「本群没有红包」 | fast_path 门禁 | （历史） |
| 2 | 12-08 | 只答一半（名单+写歌只回名单） | coverage | （历史） |
| 3 | 12-08 | 模型超时却回正常答案 | model_error 策略 | （历史） |
| 4 | 12-12 | 总结群发言只查到一条 | 检索层 | `b6061ea` |
| 5 | 12-12 | 回复里出现【消息原文】整段 | 发送出口 | `5dfd902` → `3dded8e` |
| 6 | 12-12 | 「你老婆是谁」弹出提问人通讯录卡片 | 意图契约 + 事实校验 | `3f1f7fb` |
| 7 | 12-14 | V2 任务状态重启即丢、多 worker 不共享 | 状态层 | `3dded8e` |
| 8 | 12-14 | 记忆写入门禁可被绕过 | 写入层 | `3dded8e` |
| 9 | 12-14 | `search_chat` 收到未声明参数 `time` | 工具参数契约 | `1eb828d` |
| 10 | 12-14 | 「回顾…聊了哪些话题」答成群成员列表 | 向量准入 | `0613169` |
| 11 | 12-14 | 多诉求消息只答第一问 | 意图决策层 | `05f47b7` |

---

## 坑 1：红包抢答成「本群没有红包」

- **现象**：意图模型 API 连接失败 → 规则兜底 → 红包快路径抢答，把任何问题都答成「本群没有红包消息」。
- **根因**：`_model_allows_fast_path` 对不可信来源（`rule-fallback` / `rate-limit`）**fail-open**——模型挂了反而给了快路径最高信任。
- **修法**：在 `agent_core/fast_path.py` 用 `FastPathSpec(untrusted=deny/allow/pattern)` 一处裁决，不可信来源默认 deny；删掉 handler 内部各自的 `_redpacket_worth_answer` / `_product_link_worth_answer` 判断。
- **黄金用例**：`redpacket_worth_matrix` / `fast_path_matrix_consistent`。
- **教训**：**失败降级不能变成越权**。模型失败是「没认出来」，不是「确认了某个意图」。任何"handler 自己判断要不要执行"的设计都是反模式——它把 I5 复制 N 份，必然漏。

## 坑 2：只答一半（名单 + 写歌只回名单）

- **现象**：「我们部门的产品经理分别是哪几个，根据他们的姓氏写一首歌」只回了名单，第二问被吞。
- **根因**：确定性查人快路径执行完直接 `return`，绕过覆盖校验。
- **修法**：快路径只返回 `PartialAnswer`，覆盖由 `coverage.resolve_gaps` 唯一判定，缺口交回管线补答一次；删掉散落的 `_rest_clauses` / `_policy_rest_questions`。
- **黄金用例**：`rest_clause_matrix` / `role_half_answer_20261208`（答案级）。
- **教训**：I2 覆盖必达。子问题要么被标记覆盖，要么在答复中显式说明未覆盖。handler 不得自行 send 后返回。

## 坑 3：模型超时却回正常答案

- **现象**：模型链路超时/连接失败，机器人却回了「本群今天没有红包」之类的正常结论，用户被误导。
- **根因**：异常被吞，降级结果冒充了答案。
- **修法**：`mark_abstain` 在 `agent_intent` 一处判定 `abstain_kind`（model_error / unrecognized），下游只读 `clarify_question`；`_with_model_error_notice` 统一在 compose 阶段说明原因。
- **黄金用例**：`model_error_notice` / `clarify_carries_model_error_notice` / `golden_model_error_answer`。
- **教训**：I3 故障必告。宁可少答、如实说查不到，不可假答。禁止用「AI 开小差」这类含糊话术掩盖真实原因。

---

## 坑 4：总结群发言只查到一条（提交 `b6061ea`）

- **现象**：`@智能小助手 总结群发言` → 「目前只检索到 1 条：…当前群内近期只有你这一条发言」。
- **日志证据**：
  ```
  80945 [TOOL] search_chat -> 最近消息共 1 条（发言人分布：邹京龙 1 条）
  80935 [ROUTE] 向量准入拦截(content_evidence_required) intent=speaker_stats
  80986 [INTENT] intent=speaker_stats slots={'time':'全部',...}
  ```
- **根因**：`rag_lite_retrieve` 把**问题里的抽象词**（「总结 / 群 / 发言」）当关键词硬过滤：
  ```python
  if tokens and not any(t.lower() in haystack for t in tokens):
      continue
  ```
  群里绝大多数消息（「改造中」「构建失败了」）不含这些词，全被丢弃，只剩提问者自己那句含「总结群发言」的消息。
- **修法**：`rag_lite_retrieve` 新增 `strict` 参数；`_tool_search_chat` 按 `chat_evidence_need().mode` 传：
  - 显式关键词 → `strict=True`，保留精确过滤；
  - 总结/画像类内容型问题 → `strict=False`，全量近期消息交给 2-gram 打分 + LLM 重排。
- **黄金用例**：`rag_summary_uses_all_messages`（旧行为候选 1 条，新行为 3 条），先失败后转绿。
- **教训**：**内容型问题的问题词不是消息主题词**。「总结群发言」里的「总结/群/发言」是动作+范围，不是要检索的词。硬过滤抽象词等于自杀式召回。

## 坑 5：回复里出现【消息原文】整段（提交 `5dfd902` → `3dded8e`）

- **现象**：主动接话的回复结尾出现：
  ```
  【消息原文】
  - 时间: 2026-12-12 16:31:30｜发言人：智能小助手｜原文：查邹京龙的日程…
  - 时间：2026-12-12 16:29:03｜发言人：智能小助手｜原文：我确实有些事做不了…
  ```
- **日志证据**：
  ```
  82489 [TOOL] search_chat -> 最近消息共 40 条…必须依据下面的原文概括/创作
  82492 [EVT] 智能小助手: '…📅\n\n【消息原文】\n- 时间: …'
  ```
- **根因**：`search_chat` 回喂的原文证据块被模型整段复述进对外答复。
- **第一版修法（已淘汰）**：在 `message_delivery.sanitize_outbound` 加 `_RAW_EVIDENCE_BLOCK_RE` 出站正则截断。用户指出这是**出站打补丁**，不是结构性修复。
- **最终修法**：
  - `compose_turn` 新增 `polish` 钩子，作为发送前唯一文本处理点；
  - 主链、主动接话、主动检索三个 LLM 出口注入 `tool_evidence._enforce_chat_evidence`；
  - 删除出站正则——证据块在 compose 前由归属点裁决，出站层只做脱敏/工具标记清理。
- **黄金用例**：`evidence_stripped_before_compose`。
- **教训**：**出站正则截断是止血，不是治病**。证据块应"在结构上不可达"，而不是"发出去前擦掉"。用户没明确要原文时，`_enforce_chat_evidence` 会剥离；明确要时才附加规范块。

## 坑 6：「你老婆是谁」弹出提问人通讯录卡片（提交 `3f1f7fb`）

- **现象**：`@智能小助手 你老婆是谁` → 弹出邹京龙的职位/部门/主管/组织卡片。
- **日志证据**：
  ```
  82986 [INTENT] intent=person_profile goal=查邹京龙配偶 conf=0.6
         slots={'target_ref':'你','target_name':'邹京龙','target_type':'person','attribute':'配偶'}
  82992 [EVT] 智能小助手: '邹京龙，Carter（邹京龙）- 职位：前端开发工程师…'
  ```
- **根因**：意图 prompt 把提问人注入了**两次**：
  ```
  constraints_text = f"- 当前用户：{sender}…"
  user_text += f"当前用户：{sender}…"
  ```
  模型把第二人称「你」（指机器人自己）错误解析到 `当前用户`（邹京龙），再凭空造出原句里不存在的 `target_name=邹京龙`、`attribute=配偶`——违反系统自己的不变量「current_input 是唯一事实来源，不编造原文没有的实体」。
- **被否决的错误修法**：我最初写了 `PERSON_PROFILE_FIELDS` 字段白名单 + 隐私词黑名单（`配偶/老婆/老公/…`）。用户明确批评：
  > 「杜绝一切代码 用假智能来 掩盖真智能 少用打补丁 加正则的方式来修复代码 来掩饰问题 最小侵入性修改代码」

  该版本**全部回滚**，仓库中无残留。
- **最终修法（两处，零关键词）**：
  1. `intent_exemplars.py` 的 chitchat 补 3 条标注示例：`你老婆是谁 / 你有对象吗 / 你今年多大`——这是仓库规定的 badcase 入口，让模型**真正理解**这是玩笑（实测模型改判 `chitchat(banter) conf=0.9`）；
  2. `preprocess.normalize_slots` 唯一规范化点：`target_name` 若未在原句出现则丢弃——落地已有不变量，不猜语义、不维护词表。
- **黄金用例**：`bot_self_reference_grounded`（先失败 `exemplar=group_owner`，后转绿 `exemplar=chitchat`）。
- **教训**：**补 few-shot 让模型真懂，代码只守结构性事实**。绝不用关键词黑名单在数据层面"假装理解"。第二人称「你/您」永远指助手自己，`当前用户` 只用于解析「我/咱/本人」。

## 坑 7：V2 任务状态重启即丢（提交 `3dded8e`）

- **现象**：`v2_task_state.TaskStore` 是进程内 dict + 独立 RLock/TTL，重启丢失、多 worker 不共享。
- **根因**：与其他跨轮状态（澄清/请假草稿/禅道待确认）走的不是同一套存储。
- **修法**：`TaskStore` 改用 `agent_core.turn_state.StateDict`（sqlite+TTL+统一锁）；删自有 dict/锁/TTL 判断；复合读-改-写复用 `StateDict.locked()`；公开 API（`start/get/update/resolve_turn/append_*/claim_delivery/mark_delivery/drop`）零改动，`v2_build_flow` 无需修改。key 用 `(chat_id, user_id)` 序列化为稳定字符串；`asdict` 持久化、`_to_state` 还原（key 从 list 转回 tuple）。
- **黄金用例**：`v2_task_store_unified`（跨实例可见、投递幂等、接续语义、drop 全等价）。
- **教训**：**跨轮状态只有一个归属点**。进程内状态是"安全降级"的借口，不是设计。多 worker 共享是分布式运行时的基本要求。

## 坑 8：记忆写入门禁可被绕过（提交 `3dded8e`）

- **现象**：`check_memory_write` 只在 `reply_bot` 和 `memory_cli add` 两个调用方出现；`memory_router.write` 和其他直接调用 `MemoryStore.save_candidate` 的路径完全绕过。
- **根因**：门禁判断放在调用方而不是数据层——新增调用方必然忘记。
- **修法**：
  - 下移到 `MemoryStore.save_candidate` / `approve` 内部，`MemoryGuardError` 拒绝；
  - 候选表增 `anchor` / `evidence_json` 溯源列（含旧库 ALTER 迁移），供 approve 复核；
  - 三个调用方重复判断删除；`memory_router.write` 自动被覆盖。
- **黄金用例**：`memory_write_guard_at_store`（未锚定 Fact 在 store 层被拒、approve 同样过门禁）、`memory_add_uses_guard`（所有写入路径都经过 store 层唯一门禁）。
- **教训**：**"所有写入必经 X"必须在存储层保证**，不能靠调用方自觉。`agent_override` 早有先例注释「显式声明，避免被当成幻觉参数留痕」——同一原则。

## 坑 9：`search_chat` 收到未声明参数 `time`（提交 `1eb828d`）

- **现象**：日志告警 `[TOOL] search_chat 收到未在 params 中声明的参数: ['time']`。
- **日志证据**：
  ```
  [INTENT] source=llm intent=general slots={'time':'今天',...}
  [PLAN] 采用意图阶段自主计划: 总结今天群聊 steps=['search_chat']
  [TOOL] search_chat 收到未在 params 中声明的参数: ['time']
  ```
- **根因链**：模型在 `plan[].input` 输出 `time` → `registry.validate_params` 故意透传未知参数（注释称"可能有工具读取未登记参数，剔除会静默破坏行为"）→ `plan.from_intent` 把透传后的 args 当工具参数 → `search_chat`（只认 keyword/days）收到 time。
- **静态核查发现注释的担忧属实，但根因是契约声明缺失**：
  | 工具 | 实际读取但没声明的参数 |
  |---|---|
  | `search_contact` | `gender` |
  | `search_web` | `q`、`search_depth` |
  | `gitlab_search_code` | `keyword` |
  | `send_dm` | `dry_run` |
  | `create_todo` | `task` |
  | `submit_leave` | `images` |
  （其余 `data.get("ok")` 等是 API 响应字段，静态分析误报。）
- **修法**：
  1. 补齐 6 处 params 声明（别名也显式登记）；
  2. `validate_params` 在唯一归属点**剔除**未声明参数，仍留痕（文案改为「丢弃未声明参数（模型幻觉）」）；
  3. 顺带修相关既有问题：工具支持别名但 required 只认主参名——给契约加 `aliases` 元数据，`query/q`、`query/keyword`、`title/task` 三组登记，required 检查认别名。
- **黄金用例**：`unknown_tool_params_dropped`（time 被剔除、已声明别名保留、-plan 干净）。
- **教训**：**契约声明必须与工具实际读取一致**。"可能存在工具读未登记参数"是契约缺失的理由，不是透传的理由。参数该不该存在，只在 `registry.validate_params` 一处裁决。

## 坑 10：「回顾…聊了哪些话题」答成群成员列表（提交 `0613169`）

- **现象**：`@智能小助手 回顾一下今天群里聊了哪些话题` → 「本群『创通前端小分队』，群主叶智强，成员 4 人，机器人 5 个…」。
- **日志证据**：
  ```
  86201 [ROUTE] 向量层命中 intent=group_members score=0.701 margin=0.1518 例句='当前群一共多少人'
  86202 [CONF] score=0.6 band=mid reasons=['vector_similarity=0.701',...]
  86203 [INTENT-GATE] intent=group_members mode=execute decision=continue
  86204 [REPLY][GROUP-MEMBERS] -> 成功
  ```
- **根因**：向量层**替模型做了裁决**。它只该召回候选，但 `intent_admission.check` 对 0.65~0.70 分、margin 0.02~0.15 这种"自己都不确定"的结果仍然 `allow`，跳过 LLM 直接走群成员快路径。
- **决定性对照实验**（用户判断"向量层是不智能的首要原因"后被验证）：
  | 裁决方 | 同一问题的判断 |
  |---|---|
  | 向量层 | `group_members` 0.6501 / margin 0.0228，匹配「当前群一共多少人」 |
  | 意图大模型 | `general`，goal「回顾今日群聊话题」← 才是真实意图 |
- **修法**：在 `intent_admission.check`（向量 accepted 结果的唯一准入裁决点）收紧门禁：
  - `score < 0.75` 或 `margin < 0.06` → `defer`，理由 `vector_low_confidence`；
  - 高置信命中仍 `allow`——按 I5 是**收紧门禁**，不是拆除确定性快路径；
  - 内容型问题判定（content_evidence_required）保留在前，defer 理由仍可观测。
- **黄金用例**：`low_confidence_vector_defers`（低置信/边缘命中 defer，高置信 allow）。
- **教训**：**向量只负责召回与打分，绝不裁决意图**。低分或 top1/top2 咬得太近时，相似度不足以支撑跳过 LLM。换一个问法就答错，根因几乎一定是某个"快路径"越权。

## 坑 11：多诉求消息只答第一问（提交 `05f47b7`）

- **现象**：`@智能小助手 群里有几个机器人？根据他们的名字猜一下他们的性别和用途` → 只列了群成员和机器人，完全没猜性别/用途。
- **日志证据**：
  ```
  86201 [ROUTE] 向量命中 group_members 0.701 → 跳过 LLM
  86206 [EVT] 机器人: '本群…成员 4 人，机器人 5 个：…'
  journal turn.answered: sub_questions 为空
  ```
- **两层根因**：
  1. 向量抢答（坑 10 已修）；修后这条会走 LLM，LLM **正确拆出两条 sub_questions**：
     ```
     sub_questions = [{'text':'群里有几个机器人','answer_type':'count'},
                      {'text':'根据名字猜性别和用途','answer_type':'text'}]
     ```
  2. 但 `intent_layer.resolve_intent_decision` 仍把 `final_intent` 留在 `group_members`：单点 handler 只答第一问；且 `group_members` 不在 `ENFORCEABLE_INTENTS`，coverage 也不补答第二问。
- **修法**：在意图决策唯一裁决点做结构性升级——模型已给出 ≥2 条 sub_questions，说明它已完成"多个独立诉求"的理解，决策层直接采用：`final_intent = multi_task`，`subtasks` 取 sub_questions 文本，每条子问题经完整路由（有 handler 走 handler，否则回 LLM）。**不靠「？/先…再…」这类问法正则补拆**。
- **黄金用例**：`multi_subquestions_upgrade`（先失败 `intent=group_members tasks=0`，后转绿 `intent=multi_task tasks=2`）。
- **事故回填**：`multi_task_group_bots_20261212`（trace `tc76b905f`），断言覆盖「机器人/性别/用途」。
- **教训**：**模型给出的结构化拆分要尊重**。sub_questions 是模型已完成的理解，不要再用问法正则重新拆一遍——那既漏又重复。I2 覆盖必达：一条消息的每个诉求都要有归属。

---

## 被否决的错误修法（重点警示）

这几条都真实发生过，用户明确否决，**禁止重新引入**：

| 错误做法 | 为什么错 | 正确做法 |
|---|---|---|
| 在 handler 里加关键词/正则判断"要不要执行"（`_redpacket_worth_answer` 等） | 把 I5 复制 N 份，必然漏；同类判断越改越多 | 在 fast_path 注册表声明 intents/scopes/guard，一处裁决 |
| 用 `PERSON_PROFILE_FIELDS` 白名单 + 隐私词黑名单解释「你老婆是谁」 | **假智能掩盖真智能**：用数据判断假装理解语义 | 补 few-shot 让模型真懂；代码只做"实体必须在原句出现"的结构校验 |
| 在 `sanitize_outbound` 出站正则截断【消息原文】 | 出站打补丁，证据块仍进入 compose | 在 compose 前由 tool_evidence 唯一裁决，让证据块结构上不可达 |
| 在 `chat_evidence_need` 再加一层「回顾/梳理」动词枚举 | 换个问法又错，永远枚举不全 | 收紧向量准入门禁，让低置信/歧义命中交回 LLM |
| 因为"可能破坏行为"而透传未知工具参数 | 契约声明缺失不是透传的理由 | 补齐声明 + 唯一校验点剔除 + aliases 元数据 |

## 通用教训（跨坑提炼）

1. **判断上移，唯一归属**：修复一个问题时，先问"该不变量应由哪个阶段统一保证？"。让同类判断**少一处**才是对的，**多一处**就是错的。
2. **向量只召回不裁决**：低分/低 margin 的命中必须 defer；高置信才 allow。快路径只收紧门禁，不拆除。
3. **模型结构化输出要尊重**：sub_questions、typed slots 是模型已完成的理解；不要再写一遍正则去"识别"它。
4. **失败降级不能越权**：模型/工具失败 → 如实说明，不得用降级结果冒充答案（I3/I4）。
5. **写入门禁在存储层**："所有写入必经 X"不能靠调用方自觉。
6. **黄金用例先行**：没有失败用例不动代码（AGENTS.md §2.2）。每条事故回填 `evals/answer_cases.json`（带 trace）。
7. **禁止整体重写 `reply_bot.py`**：约 8000 行，只做定点抽取。
8. **测试不要真实发群消息**：用黄金用例 + 纯函数调用复核；真实链路观测走日志分析。
