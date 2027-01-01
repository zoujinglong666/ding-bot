# 简历深挖面试题库（AI 应用工程向 · AI 面试官视角）

> 依据：本仓库真实设计、真实事故与可执行验证（截至提交 `f434747`，2026-12-27）。
> **不编造**任何不存在的经历、指标或成果；每题都附「真实事故与证据」，可回溯到 `docs/PITFALLS.md` 坑号、
> `tests/run_verified.py` 黄金用例名或对应测试文件。
>
> 定位：偏 **AI 应用工程 / LLM Agent 工程** 岗位——Prompt 与上下文工程、结构化输出与模型路由、
> Function Calling 与多步规划、RAG 与证据门禁、幻觉质检、多轮会话、记忆与自我修复、评测与可观测。
> 规模：**40 题**（A–H 八组），每题附「**60 秒回答模板**」、深挖追问及其「**解答思路**」、参考要点、真实事故/黄金用例证据与红旗信号。
> 相关文档：`docs/README.md`（文档地图）、`AGENTS.md`（不变量与禁止事项）、`docs/PITFALLS.md`（45 个事故实录）、
> `docs/PIPELINE.md`、`docs/REPLAY.md`、`docs/ARCHITECTURE_REVIEW.md`、`docs/FAKE_INTELLIGENCE_AUDIT.md`。

---

## 0. 怎么用这份题库

- **面试官**：先看 §1 的简历钩子映射，按候选人简历上写的条目挑 4–6 题；每题从「深挖追问」里追 2 层，再对「参考要点」和「红旗信号」。
- **候选人自测**：遮住参考要点与证据，只看题目和追问自答；答不出的题去对应坑号/测试补课。
- **追问解答思路**：每道「深挖追问」下方直接给出对应「**解答思路**」，先自己口述再看思路；它讲答题要点和因果，不是逐字背诵稿。
- **60 秒回答模板**：每题「考察点」后是第一人称口述骨架（约 150–280 字），按「设计动机 → 关键机制 → 真实证据」组织；先在 60 秒内讲完整，再按「深挖追问 / 参考要点」展开，模板不是逐字背诵稿。
- **原则**：好答案不是背结论，而是能说清「**判断该由哪一层唯一保证**」和「**用什么可执行用例证明没改坏**」。

---

## 1. 简历钩子 ↔ 题目映射

| 简历上的写法（示例） | 主问 | 追问关联 |
|---|---|---|
| Prompt 工程、Claude 最佳实践、Guardrails、提示词基线 | Q1 | Q2、Q13、Q14 |
| 上下文工程、多轮会话、工具目录、前缀缓存 | Q2 | Q10、Q11 |
| 结构化输出、意图契约、能力注册表、双写灰度验收 | Q3 | Q4、Q6 |
| 向量路由、语义标签、快路径、不可信来源 defer | Q4 | Q6、Q17 |
| 模型网关、模型链 / failover、429/402、超时与成本 | Q5 | Q13、Q18 |
| 去规则化、假智能审计、语义标签、词表唯一出处 | Q6 | Q4、Q14 |
| Function Calling、工具契约、失败归因、沙箱、批量参数 | Q7 | Q8、Q12 |
| 多步规划、计划局部隔离、TaskSpec、并发与超时预算 | Q8 | Q7、Q17 |
| 写操作确认、human-in-the-loop、跨轮状态机 | Q9 | Q11、Q14 |
| 会话式触发、智能结束/静默结束、上下文隔离 | Q10 | Q2、Q11 |
| 澄清接续、引用块、待确认跨入口一致 | Q11 | Q2、Q9 |
| RAG、群聊总结、证据门禁、URL/视频素材抽取、Agent Reach | Q12 | Q1、Q13 |
| 回复质检、幻觉拦截、事实断言/人数/引用校验 | Q13 | Q5、Q18 |
| 提示注入防护、隐私边界、roleplay 门禁、权限 | Q14 | Q1、Q9 |
| 长期记忆、FTS5/BM25 + embedding + 时间近因 + RRF | Q15 | Q18 |
| 自我修复 Agent、只读日志切片、安全动作白名单 | Q16 | Q18、Q20 |
| 单出口、覆盖必达、六阶段流水线、架构守卫 | Q17 | Q1、Q8 |
| 评测体系、答案级/任务级 KPI、黄金用例、真实日志采集 | Q18 | Q1、Q19 |
| 回放器、diff 验证重构等价 | Q19 | Q21 |
| LLM 可观测、执行日志面板、SSE、只读诊断 | Q20 | Q5、Q16 |
| 测试隔离、单实例、只读缓存一致性 | Q21 | Q19、Q5 |
| 提示词质量门禁、hash 基线、示例覆盖检查 | Q22 | Q1、Q24 |
| 语义标签、示例相似度、embedding/ngram 回退 | Q23 | Q4、Q6 |
| 静态前缀、token 成本、紧凑 prompt 影子实验 | Q24 | Q2、Q5 |
| 多模型分工、模型链、故障域、可选辅助调用 | Q25 | Q5、Q29 |
| 模型输出不可信、受控槽位、fail-closed | Q26 | Q3、Q9 |
| 请假/禅道确定性工作流、分阶段确认、worktree 隔离 | Q27 | Q9、Q30 |
| 权限、写操作闸门、幂等去重、审计最小化 | Q28 | Q9、Q37 |
| 分阶段预算、并发上限、同轮超时复用 | Q29 | Q5、Q8 |
| StateDict：SQLite + TTL + 锁、跨轮状态 | Q30 | Q9、Q10、Q11 |
| 入站网关、机器人过滤、主动接话 fail-closed | Q31 | Q10、Q4 |
| 消息去重、chat_messages 幂等、Outbox 对账 | Q32 | Q9、Q21 |
| 打卡提醒、ReminderLedger 幂等、固定命令 | Q33 | Q6、Q31 |
| 群聊 RAG-lite、strict 过滤、LLM 重排降级 | Q34 | Q12 |
| 外部素材、Agent Reach、URL 摘要、字幕 | Q35 | Q12、Q14 |
| 长期记忆写入锚定、冲突检测、离线 dreaming | Q36 | Q15 |
| 日志隐私、只读切片、脱敏、评估采集边界 | Q37 | Q16、Q20 |
| 可观测事件模型、五张表、trace_id | Q38 | Q20、Q16 |
| 架构守卫：AST/结构测试锁不变量 | Q39 | Q17、Q3 |
| 工程交付：CI 门禁、单实例、健康检查 | Q40 | Q21、Q18 |

---

## 2. 核心题（40 题）

### A. LLM 工程：提示词、上下文、结构化输出、路由与模型网关（Q1–Q6）

---

#### Q1 ｜ 提示词工程：为什么说「提示词只降低出错概率，机制兜底才负责不发出」？

**简历钩子**
> 「借鉴 Claude Prompt 最佳实践与四篇 Guardrails 指南改造主 prompt、规划器和网页摘要，并配提示词质量门禁与基线。」

**考察点**：是否真理解 prompt 的边界（降低出错概率，不是流程约束）；能否把 prompt 改动与代码侧约束、回归门禁配套落地。

**60 秒回答模板**
> 我改提示词只把它当降低出错概率，不靠它兜流程。主 prompt 按 role/context/format/security/behavior/output_format/tools/examples/constraints 分区，结构化 few-shot 把否定式改成正向动作；网页问答先摘原句再作答。底线在代码：出站拦泄露、发送前质检、证据门禁、覆盖校验、故障话术各自独立；改动用 test_prompt_quality 和 prompt_baseline hash 基线防漂移。

**深挖追问**
1. 主 system prompt 为什么改成 XML 分区？分了哪些区？规划器提示词做了哪些改造？
   - **解答思路**：XML 分区把角色、上下文、格式、安全、行为、输出格式、工具、示例和约束分开，模型更容易遵守边界，工程上也能逐段测试和审计；主 prompt 分 role/context/format/security/capabilities/behavior/output_format/tools/examples/constraints，规划器 `PLANNER_SYSTEM` 也做分区并配 5 组 Q→JSON 示例。分区让稳定规则和动态内容分离，也为前缀缓存和门禁检查提供结构。
2. 为什么把「不要 markdown」改成「只输出一个 JSON 对象」？否定式太多有什么问题？
   - **解答思路**：否定式只告诉模型「别做什么」，模型仍不知道应该输出什么，多个否定句还容易互相冲突；改成正向动作，例如「只输出一个 JSON 对象」比「不要 markdown、不要解释、不要加代码块」更可执行、更可验证。仓库把否定式从约 63 处降到 33 处，并用 `test_prompt_quality` 设上限防止回流。
3. 网页问答/长文摘要为什么要求先在 `<quotes>` 摘原句再作答？引文和结论的关系怎么约束？
   - **解答思路**：要求先在 `<quotes>` 摘出支持结论的原句，是让答案先绑定原文证据、再基于证据生成；没有原句支撑的结论要删除，并明确写「原文未提及」，把不确定性和模型记忆隔开。网页摘要 prompt 还把正文放 `<document>`、任务放 `<task>`，减少指令和资料混淆。
4. 哪些东西绝不靠提示词自觉？代码侧对应的兜底在哪？
   - **解答思路**：提示词只降低出错概率，不能保证流程不被绕过；代码侧独立的兜底包括 `sanitize_outbound` 拦内部标签和提示词泄露、`reply_qc` 发送前质检、`verify_grounding` 证据门禁、`coverage` 覆盖校验、`pipeline.degrade` 故障告知，以及权限和写确认状态机；这些不依赖模型是否记得提示词。
5. 提示词改了怎么防止无意漂移或退化？基线没更新会怎样？
   - **解答思路**：提示词当代码资产管：`tests/test_prompt_quality.py` 锁 XML 分区、标签配对、示例数、否定式上限和固定话术，`evals/prompt_baseline.py --check` 对提示词常量做 hash 漂移检测。无意改动会让基线检查失败；有意修改必须显式 `--update` 并随评审说明差异，避免悄悄改变行为。

**参考要点**
- 主 prompt XML 分区：`<role>/<context>/<format>/<security>/<capabilities>/<behavior>/<output_format>/<tools>/<examples>/<constraints>`；关键否定式改正向动作；3 组结构化 few-shot（完整输出 / 证据作答 / 权限拒绝）。`agent_planning.PLANNER_SYSTEM` 分区 + 5 组 Q→JSON 示例；`_summarize_webpage()` 把正文放 `<document>` 置顶、任务放 `<task>`，要求先在 `<quotes>` 摘出支持答案的原句，无支撑的结论删掉并写「原文未提及」。
- 否定式从约 63 处降到 33 处，XML 标签 28 个全部配对（量化记录见 `PROJECT_GUIDE.md` §5.1）。
- 机制兜底（不靠模型自觉）：出站 `message_delivery.sanitize_outbound()` 拦内部标签/提示词泄露（`[LEAK]`）；`reply_qc` 发送前质检；`verify_grounding` 证据门禁；`coverage` 覆盖校验；`degrade` 模型故障话术。**提示词解决「模型没想到」，代码侧约束解决「流程没有关」；只改 prompt 的修复不算完成**。
- 提示词门禁：`tests/test_prompt_quality.py` 锁定 XML 分区、至少 3 组示例、否定式 ≤40、固定拒答话术、不可信内容策略；`evals/prompt_baseline.py --check` 对提示词做 hash 漂移检测（`evals/prompt_baseline.json`），有意修改需 `--update`；`evals/check_exemplars.py` 检查意图示例覆盖与区分说明。

**真实事故与证据**
- 坑 5（模型照抄工具原文/固定前缀）→ 历史消息不得再出现可被照抄前缀（`history_no_stale_prefix`）、compose 前剥离证据块；坑 29（roleplay 编造人物）→ 门禁只看结构化信号；坑 33（无统一质检）→ `reply_qc`；提示注入/越狱策略见 `PROJECT_GUIDE.md` §5.2 与 `reply_bot.build_messages` 的 `<untrusted_content_policy>`。
- 文件：`PROJECT_GUIDE.md` §5、`app/runtime/reply_bot.py::build_messages`、`evals/prompt_baseline.py`、`tests/test_prompt_quality.py`、`tests/test_message_sanitizer.py`。

**红旗信号**
- 只会说「加一句 prompt 要求它不要编」或「把温度调到 0」。
- 不知道提示词还有质量门禁、hash 基线和出站泄露拦截。

---

#### Q2 ｜ 上下文工程：历史、引用、工具目录和会话状态怎么进 prompt，才不变成噪声或泄漏？

**简历钩子**
> 「多轮上下文隔离、引用块处理、意图 prompt 工具目录从注册表派生、静态前缀优选供缓存命中、会话状态注入。」

**考察点**：上下文不是「把消息全丢进去」；能否按作用域隔离、按稳定性排序、按泄漏风险裁剪，并知道缓存键的坑。

**60 秒回答模板**
> 上下文我按作用域切分：历史只以 user 角色注入，并清掉可能被照抄的固定前缀；引用块只占首行，切子问题和匹配指令前先 strip_quoted 剥掉，避免把引用当本轮诉求。会话上下文按 chat_id 加 sender 隔离，活跃会话优先本人多轮，不回退旧 histories。工具目录从 TOOL_REGISTRY 派生，写工具永不进目录；静态段放最前、动态上下文和会话状态放后面以命中前缀缓存，memo 键也带会话状态防串缓存。

**深挖追问**
1. 历史消息为什么必须以 `user` 角色注入？为什么还要禁止历史里出现某些会被照抄的固定前缀？
   - **解答思路**：历史若以 system/assistant 等角色注入，模型可能把历史内容当高优先级指令，或被旧答案影响；统一 `user` 角色并按本轮问题降权，能避免权限提升和角色混淆。历史里还被清掉可被照抄的固定前缀，防止模型把旧格式、旧工具输出原样复读（坑 5），`history_roles`/`history_no_stale_prefix` 守卫这一口径。
2. 引用块为什么要「只占首行、切子问题/匹配指令前先剥掉」？它为什么容易被误当成本轮诉求？
   - **解答思路**：引用块是用户在引用别人的话，不代表本轮诉求；统一只取首行并先 `strip_quoted`/`ask_text` 剥掉引用，再做子问题切分和指令匹配，避免把引用里的多诉求、命令或「@」当成本轮任务。`intent_contract.quotes_only` 还会过滤只在引用块里出现的子问题，群聊/私聊共用 `with_quoted_context`。
3. 活跃会话期间上下文如何隔离？本人多轮 vs 群内他人消息怎么放？挂起澄清如何按提问者隔离？
   - **解答思路**：活跃会话上下文按 `chat_id|sender` 隔离：本人多轮优先放入，再附加会话期间群内他人消息并做上限裁剪，活跃会话期间不回退旧的全局 `histories`，避免新会话继承旧上下文。挂起澄清以 `chat_id\0asker` 为键，别人的澄清挂起不会吞掉当前用户消息；结束会话也只清本人挂起。
4. 意图 prompt 里的工具清单和参数说明从哪来？为什么写工具永远不能进目录？静态段为什么必须排在动态段前面？
   - **解答思路**：工具清单和参数说明从 `TOOL_REGISTRY`/契约派生，包含类型、别名、槽位、枚举和说明，避免 prompt 手写副本与实际契约漂移。写工具永不进意图模型可见目录，因为意图阶段不需要也不应该让模型决定写操作；静态目录放最前、动态原文和会话状态放后，稳定前缀一致才能命中供应商前缀缓存，预热与真实请求也使用同一前缀。
5. 意图 memo 缓存键里为什么要包含会话状态？预热在什么情况下跳过？
   - **解答思路**：意图 memo 缓存键包含会话状态和动态上下文 hash；同一句「谢谢」在有活跃会话时可能表示收尾，无会话时只是寒暄，状态不同结果不同，不带会话状态会串缓存。在线活跃回合过多（`_ACTIVE_TURNS > 3.0`）时跳过预热，避免预热请求和真实用户请求争用模型通道、拖高首响延迟。

**参考要点**
- 历史只以 `user` 角色注入，历史里不得出现会被照抄的固定前缀（`history_roles` / `history_no_stale_prefix`）；引用块口径唯一在 `app/agent_core/common/text.py`（`strip_quoted`/`ask_text`），群聊/私聊共用 `chat_tools.with_quoted_context`；`intent_contract.quotes_only` 判「只出现在引用块里的子问题」不是本轮诉求。
- 会话上下文：`conversation_session` 按 `chat_id|sender` 隔离；`record_history` 只向活跃会话 `record_turn`；`_recent_context`/`build_messages` 优先会话上下文（本人多轮 + 会话期间群内他人消息，按上限裁剪），活跃会话期间**不回落旧 `histories`**；挂起澄清键为 `chat_id\0asker`，他人挂起不吞掉本条消息。
- `_intent_static_head` 从 `TOOL_REGISTRY` 派生完整工具说明与参数元数据（类型/别名/槽位/枚举/说明），不截断成 80 字；**不传 tools 时用管理员只读目录**（最大真实请求目录，写工具永不进任何工具目录）。静态段排最前、动态段（原文/上下文/示例/session_state）在后，供应商前缀缓存才能命中；预热与真实请求前缀逐字一致。
- `classify_intent_llm` 动态注入 `# session_state`（来自 `conversation_session.prompt_state`）；memo key 包含会话状态/上下文 hash，避免「谢谢」在有会话与无会话之间缓存串用；`INTENT_WARM_MIN_QUIET` 在活跃回合过多（`_ACTIVE_TURNS > 3.0`）时跳过预热，不与在线请求争用模型通道。
- 意图 prompt 的工具参数说明来自契约单点（`params.time.slot` 等），不再在提示词里维护参数副本（P1 已收敛）。

**真实事故与证据**
- 坑 20（引用/澄清接续缺失）、坑 25（多任务外部话题子句被整句 scope 改写）、坑 22（同问第二次因缓存/防抖回「试了几次还是拿不准」）。
- 黄金：`history_roles`、`history_no_stale_prefix`、`quote_not_request`、`intent_prompt_params`、`context_clarify_merge`、`route_clarify_registers`、`session_silent_end`。
- 代码：`app/runtime/reply_bot.py::_intent_static_head` / `classify_intent_llm`、`app/agent_core/conversation_session.py`、`app/agent_core/common/text.py`。

**红旗信号**
- 把历史消息统一塞 `assistant` 角色，或把整段日志/工具结果无差别塞进 system prompt。
- 不知道前缀稳定性和缓存键的设计，也不区分会话上下文与旧历史。

---

#### Q3 ｜ 结构化输出与职责边界：模型输出 schema、意图契约、能力注册表怎么设计？能力直出为什么验收后暂不切？

**简历钩子**
> 「IntentContract / TaskSpec 统一任务契约、能力注册表一处登记、capability 双写 + 750 次真实调用验收后暂不切。」

**考察点**：结构化输出的契约意识；单一事实源；能不能用数据做「不切换」的决定（不陷入沉没成本）；知道模型与规则的职责边界。

**60 秒回答模板**
> 模型输出我只当建议，路由前必须过契约。TaskSpec.from_decision 统一子问题、计划、子任务和终态；子问题合法性由 intent_contract 判，编造或只在引用块出现的会被过滤；非法计划步骤局部丢弃且保留原步骤号。能力只登记在 CAPABILITIES，启动时 validate_registries 校验注册表一致；模型给的能力经 resolve_capability，未登记丢弃。能力直出有效率高，但去掉 tag 枚举会让路由漂移 5–8%，所以我暂不切、保留双写。

**深挖追问**
1. 模型返回的 JSON 里哪些字段算契约、哪些是观测？`TaskSpec.from_decision` 统一归一做了什么（非法 plan、重复步骤、步骤号、编造子问题）？
   - **解答思路**：契约字段是模型必须按 schema 给出的结构化决策，例如意图/能力、受控槽位、子问题、计划/工具调用、answer_type、content_need、session_control、need_clarify 和澄清问句；confidence、模型原始标签 `intent_raw`、影子日志属于观测，不直接驱动事实或越权行为。`TaskSpec.from_decision` 统一归一子问题、子任务、计划和终态，保留原始 1-based 步骤号、拒绝空/重复步骤且不重排；编造筛选词或只出现在引用块里的子问题由 `intent_contract` 过滤。
2. 为什么一个能力只登记 `CAPABILITIES` 一处？启动期 `validate_registries` 校验哪四张表一致？
   - **解答思路**：一处登记避免同一能力在路由、工具、提示词、评测中各自漂移；`CAPABILITIES` 是唯一来源，其他路由视图都由它派生。启动期 `validate_registries` 断言能力注册表、提示词示例表、工具注册表和 handler 注册表四表一致，缺一项就在启动期失败，而不是等线上问到才暴露。
3. 模型输出里的 `capability` 字段怎么被消费？`resolve_capability` 遇到未登记/冲突怎么办？
   - **解答思路**：`capability` 是模型可点名的候选能力，唯一裁决点是 `resolve_capability`：未登记能力直接丢弃并记录冲突，防止模型自造路由；已登记能力以它为准路由，原 tag 退为 `intent_raw` 只作观测。影子日志记录 `cap`、`cap_mismatch`、`cap_conflict`，方便看模型是否在能力选择上偏离。
4. 能力直出切换验收：做了多少次调用、得到什么数据、为什么最后不切？下一步怎样才切？
   - **解答思路**：真实意图模型跑了 750 次调用：capability 有效率 100%，双写期 capability 与 tag 375/375 一致；但去掉 tag 枚举后仍有 5–8% 真实流量路由漂移，其中 chitchat↔general 兜底桶约 2% 是实质退化，且 C5 答复质量尚未验证，所以暂保留双写、不切。下一步要逐条按能力语义改写描述并验证答复质量，knowledge/general 已验证有改善，其他能力验收达标后再切。
5. 「缺槽 ⇒ 澄清」为什么不能对所有意图一刀切？哪些意图还必须工程硬判缺槽？
   - **解答思路**：澄清不是越严越好：答错会造成事实造假、隐私泄露、越权或资损的写操作、导出、发送等安全关键意图，必须由工程硬判必填槽位，宁可先澄清；低风险闲聊或一般问答若一刀切要求槽位，会误伤正常问题，所以把澄清权交还模型。模型声明 `need_clarify=true` 必须带 `clarify_question`，缺省会补默认问句，避免澄清分支被空串跳过。

**参考要点**
- `app/agent_core/spec.py::TaskSpec.from_decision`：统一 sub_questions/subtasks/plan/expected_terminal/source/goal；复用 `intent_contract` 过滤编造子问题；plan 兼容 `tool+args` 与 `action+input.tool`，保留原始 1-based 步骤号、丢弃空/重复动作且不重排。`intent_contract.py::invents_filter`（凭空多出原文没有的强筛选词）/`quotes_only` 唯一判定子问题合法性。
- `app/agent_core/capabilities.py::CAPABILITIES`：能力 = 工具 + 确定性 route + 可靠性元数据（risk / 必填槽位 / 覆盖 / 快路径 / `vector_route`）；`INTENT_ROUTES`、`INTENT_TOOLS`、`FAST_PATHS.intents`、`INTENT_DEFINITIONS`、`ANSWER_COMPLETE_INTENTS` 全是派生视图；`validate_registries` 断言「注册表 ↔ 提示词示例表 ↔ 工具注册表 ↔ handler 注册表」四表一致；示例统一来自 `intent_exemplars`。
- 模型输出 `capability` + 提示词规则 20；`resolve_capability` 是「模型点名的能力能否进路由」唯一裁决点：未登记能力丢弃并记冲突，已登记能力以能力为准、原 tag 退为观测（`intent_raw`）；影子日志 `[INTENT-SHADOW]` 带 `cap/cap_mismatch/cap_conflict`。
- 切换验收 `evals/capability_cutover_eval.py`：真实意图模型 750 次调用，capability 有效率 100%，双写期 cap==tag 375/375；但去掉 tag 枚举后 5–8% 真实流量路由漂移（chitchat↔general 兜底桶约 2% 实质退化），且 C5 答复质量未验证 → **暂保留双写**；已验证 knowledge/general 按能力语义重写描述有效（分歧 14→10、准确率差 -1.03pp→+0.51pp），仍需逐条改写能力描述。
- 澄清边界（`capabilities.safety_critical`）：答错会不会造成事实造假/隐私/越权/资损？会（写操作/导出/发送等）→ 工程硬判必填槽位；不会（低风险意图）→ 澄清权归模型。`need_clarify=true` 必须带 `clarify_question`（缺省补默认问句）。
- 其它健壮性：近似意图名归一（`tests/test_intent_name_coercion.py`）、置信度校准只做观测不改路由、契约解析失败 fail-closed。

**真实事故与证据**
- 坑 15/16（取证裁决点没拦在 handler 前、名单意图乱塞）、坑 39/41；文档 `docs/ARCHITECTURE_REVIEW.md` §7（P1/P2/P2 续）、`docs/INTENT_CONTRACT_PLAN.md`。
- 黄金：`p1_clarify_authority_model`、`p2_capability_registry_equivalence`、`p2_capability_direct_output`、`p2_capability_cutover_harness`、`task_spec_contract`、`sub_question_validity_owner`、`plan_partial_isolation`；测试 `tests/test_intent_contract.py`、`tests/test_task_spec.py`、`tests/test_compact_capability.py`、`tests/test_intent_exemplars.py`。

**红旗信号**
- 说「既然模型能直接给能力名，删掉旧枚举就行」，不知道路由漂移数据。
- 把「提取公共函数」当单一事实源，或不知道启动期一致性校验。

---

#### Q4 ｜ 分层路由：快路径、向量、LLM 各自负责什么？什么时候必须 defer 给意图模型？

**简历钩子**
> 「快路径注册表 + 不可信来源默认 deny、语义标签示例、向量准入唯一裁决点、`vector_route=False`。」

**考察点**：是否知道每种路由的能力边界（延迟/语义槽位/置信度），以及「不确定就让位给模型」的工程取舍。

**60 秒回答模板**
> 我做分层路由的原则是谁能给出正确判断谁负责。快路径只处理注册表白名单里的意图，来源不可信默认 deny，handler 只负责执行，准入条件全部上移到 fast_path_guards。向量路由低置信、内容型问题、活跃会话追问，以及依赖模型语义槽位的能力统一 defer 给意图模型，这些能力声明 vector_route=False，在置信门禁之前就 defer。问法形态也用 semantic_labels 示例语义判，不再维护关键词正则；快路径矩阵变化时同步 fast_path_matrix。

**深挖追问**
1. 快路径为什么只能处理白名单意图？不可信来源（rule-fallback / rate-limit）为什么默认 deny？`untrusted=deny/allow/pattern` 分别适合什么？
   - **解答思路**：快路径是确定性强、延迟低的执行器，不是语义裁决器；只处理 `FAST_PATHS` 白名单内意图，能从根本避免红包、群成员等路径抢答其他问题。`rule-fallback`/`rate-limit` 等不可信来源没有足够语义依据，默认 deny；`allow` 只用于有强结构化 guard 且误触发可控的场景，`allow+guard` 如 product_link 需同时满足话题和索取语义，`pattern` 按明确来源模式裁决，宁可回落意图模型。
2. 每条快路径的准入判断为什么必须从 handler 搬出门禁？`GUARD_JUDGMENT_SOURCE` 记录什么？
   - **解答思路**：如果把准入 if 写在每个 handler 里，同类判断会复制 N 份，新 handler 极易忘记；统一搬到 `FastPathSpec.guard`，唯一调用点是 `model_allows_fast_path`，handler 只负责「查哪个职务、取哪条分支、怎么统计」。`GUARD_JUDGMENT_SOURCE` 登记每条 guard 的判据来源（槽位、固定命令或语义问法），让新增快路径必须显式说明依据并可审计。
3. 向量得分 ≥0.75 且 margin ≥0.06 就放行吗？哪些问题一定要 defer，理由是什么？
   - **解答思路**：分数 ≥0.75 且 margin ≥0.06 只是低置信门禁，不等于直接放行；内容型问题（总结、画像、按发言创作、查原话）、活跃会话追问，以及依赖模型语义槽位的能力都要 defer。原因是向量标签给不出证据类型、角色/部门/成员子集或收尾语义，分数高也可能答非所问。
4. `vector_route=False` 的能力有哪些、为什么？被 defer 的向量结果为什么不能再压低模型置信度？
   - **解答思路**：声明 `vector_route=False` 的能力包括联系人/部门成员/文档问答/高管/群成员/领导关系/角色成员/个人属性/工作聊天导出等，它们都依赖模型根据语义抽槽位或判断范围。命中后被 defer 的向量结果只能用于召回和观测，不能再压低意图模型的置信度，否则向量会间接劫持模型正确判断（坑 13）。
5. 问法形态（产品链接/构建状态/一把手）为什么用 `semantic_labels` 示例语义而不是关键词正则？
   - **解答思路**：问法形态是语义问题，不是词表匹配：产品链接要区分「要链接」和「问原理/怎么实现」，构建要区分日志、状态、定义问题，一把手要识别语境指代；关键词正则容易误伤否定、定义和转述。`semantic_labels` 用集中管理的正反示例和相似度阈值判断，新增例都要过 `FAKE_INTELLIGENCE_AUDIT` 审查，避免继续扩大假智能。

**参考要点**
- `app/agent_core/fast_path.py::model_allows_fast_path` 是唯一门禁调用点；`FAST_PATHS` 登记每条快路径的 `intents/scopes/guard/untrusted`；handler 只负责「怎么执行」，不判断准入；`fast_path_guards.py` 承载槽位/固定命令/问法形态/群主/产品链接；同时拒绝 `need_clarify`/`abstain` 决策走快路径。改矩阵必须同步 `tests/run_verified.py::_fast_path_matrix`。
- 不可信来源（`rule-fallback` / `rate-limit`）默认 deny；product_link 是不可信 `allow+guard`（语义拒绝定义/实现/寒暄）；`untrusted=pattern` 按来源规则裁决。
- `app/agent_core/intent_admission.py::check` 是唯一准入裁决：route accepted 后、`_intent_from_route` 前；低置信（score<0.75 或 margin<0.06）defer；内容型问题（总结/画像/按发言创作/查原话）一律 defer（`content_evidence_required`）；`session_followup=True` 强制 defer；依赖模型语义槽位的能力声明 `vector_route=False`（contact_info / dept_members / document_qa / executives / group_members / leader / relationship / role_members / self_attribute / work_chat_export），在低置信门禁前统一 defer（`model_semantics_required`）。
- 被 defer 的向量结果只作观测、不再参与置信度压制（坑 13）；`content_semantics` 的角色语义 target 只读模型 slots（删除 `_ROLE_RE`）。
- 问法形态由 `semantic_labels` 示例语义判（`product_link_request` / `top_leader_question` / `pipeline_status_question`），`GUARD_JUDGMENT_SOURCE` 登记判据来源；向量路由仍保留召回/观测价值，但不再吞模型槽位。

**真实事故与证据**
- 坑 1（红包路径越权抢答）、坑 10（回顾话题被答成群成员列表）、坑 13（defer 后向量仍压低模型置信）、坑 15、坑 17（词表冒充语义）、坑 39、坑 40（群机器人子集被向量直答）。
- 黄金：`fast_path_matrix_consistent`、`p3_fast_path_gate_owns_judgement`、`fast_path_guard_ownership`、`product_link_gate`、`vector_defers_content_questions`、`group_members_bot_subset`、`fast_path_vector_blocks_wrong`。
- 测试：`tests/test_registry_p3.py`、`tests/test_intent_quality.py`、`tests/test_real_intelligence.py`、`tests/test_group_members_bot.py`。

**红旗信号**
- 命中向量或快路径就直接答，不想「这条路由给不给得出槽位」。
- 为修误触发去关掉整条快路径，或在 handler 里再加 `if` 关键词。

---

#### Q5 ｜ 模型网关与成本/延迟：模型链失败怎么切、超时怎么算、可选调用怎么不冒充模型故障？

**简历钩子**
> 「模型网关单一 provider + 模型链、attempt 超时、429/402 归因、可选调用分类、分阶段预算与 model.called 观测。」

**考察点**：LLM 应用的可观测性与成本/延迟意识；是否把「模型调用」当成有失败模式与预算的依赖；区分真实故障与可接受降级。

**60 秒回答模板**
> 我把模型调用按可失败依赖和预算来做。网关单一 provider，模型链模式直接切下一候选，不在业务分支偷偷切；单次 attempt 独立超时，意图有总预算和一次裁剪上下文的短重试。调用都在 model.called 记模型、耗时、token、错误和取消标记，不写 prompt 与答案正文。可选辅助 tool_choice、rag_rerank、self_repair 失败不算模型故障，只有主链路失败由 pipeline.degrade 统一告知；402 触发全局冷却。

**深挖追问**
1. 为什么是「单一 provider + 模型链」而不是静默切换主备？failover 在哪发生、怎么让「这句话到底谁答的」可追溯？
   - **解答思路**：单一 provider 指对话模型走同一家 OpenAI 兼容网关，不在业务代码里悄悄切换主备导致账目、能力和提示词行为不一致；候选模型通过模型链显式声明，`create_with_failover` 按序尝试，切换由 `_notify_failover` 写 trace。这样任何一次回答都能追到实际模型、请求模型和失败候选，不会出现「降级了但用户以为原来的模型在答」；图片/视频有各自网关，不混入对话链。
2. `LLM_ATTEMPT_TIMEOUT`（20s）、`INTENT_ATTEMPT_TIMEOUT`（8s）、`INTENT_TIMEOUT`（15s×候选数）怎么理解？单模型 503 重试 vs 模型链直接切下一个，策略为什么不同？
   - **解答思路**：`LLM_ATTEMPT_TIMEOUT` 是主模型单次尝试上限（默认 20s），`INTENT_ATTEMPT_TIMEOUT` 是意图单次尝试上限（默认 8s），`INTENT_TIMEOUT` 是整轮意图预算（默认 15s×候选数），所以单次 attempt 超时、总预算和全轮预算是分层的。单模型 503 短暂重试可以等抖动恢复；模型链模式直接切下一候选，避免先卡住再重试 3 次，把整条链预算耗光。
3. 哪些调用属于「可选辅助模型」？失败怎么记？为什么日志面板要区分 warn 与 error？
   - **解答思路**：可选辅助模型由 `OPTIONAL_MODEL_PURPOSES` 定义为 `tool_choice`、`rag_rerank`、`self_repair`：失败时按降级策略走，不进主模型故障计数、不触发用户可见的模型故障话术，只记 `decision.route_failed` 等事件。日志面板因此把可选失败当 warn、主链路失败当 error；`self_repair` 在 402/429 时直接不调模型，避免雪上加霜。
4. 402 余额不足和 429 限流分别怎么处理？为什么 402 要全局长冷却？
   - **解答思路**：402 表示账户余额不足，归为计费错误，统一返回 `BILLING_ANSWER` 提示充值或更换 key，并触发 `MODEL_BILLING_COOLDOWN_SECONDS=600` 全局冷却，避免预热和多轮请求持续撞同一个失败接口；429 是限流，返回限流类明确说明并按限流策略处理，不把限流说成没有数据或正常答案。两者都遵守 I3 故障必告。
5. 模型调用怎么观测（字段、token、耗时、取消）？一个真实回合的模型延迟/成本超了，从哪里拆？
   - **解答思路**：所有模型调用经唯一观测点 `_emit_model_called` 写 `model.called`，记录模型、请求模型、耗时、尝试次数、失败模型、token usage、错误类型和取消标记，不写 prompt/答案正文。`CancelledError` 归为上层取消而不是模型故障。排障时用日志面板的 `model_calls` 和 `stages` 看每次调用用途、耗时、token 与阶段占比，再结合 trace 定位是意图、规划、重排还是主回答超支。

**参考要点**
- `app/integrations/model_gateway.py`：单一 provider（SiliconFlow，OpenAI 兼容），`chain_for()` 展开候选链（`LLM_MODELS` / `INTENT_MODELS`，单项退化为 `LLM_MODEL` / `INTENT_MODEL`）；`create_with_failover()` 按序尝试；`_notify_failover` 回调写 trace，**不做静默降级**；图片/视频有各自网关不跟随对话模型切换。
- 超时/重试：`LLM_ATTEMPT_TIMEOUT` 默认 20s、`INTENT_ATTEMPT_TIMEOUT` 默认 8s（实测正常 3s、卡死 15s+）、`INTENT_TIMEOUT` 默认 15×候选数、`LLM_RETRY_MAX` 默认 3；单模型模式 503/连接抖动短暂重试；模型链模式直接切下一个（避免「卡住 → 重试 3 次」吃光整条链预算）；`LLM_THINKING` 与 `INTENT_THINKING` 解耦（分类不被思考链拖慢）。
- 唯一观测点 `_emit_model_called`：落 `journal_events` 的 `model.called`，payload 含 `purpose/model/requested_model/latency_ms/attempts/ok/chars/failed_models/error_type/error/cancelled` 及 usage（prompt/completion/total tokens 等）；只写结构化计数不写 prompt/答案正文；观测失败吞异常不影响业务；`cancelled = isinstance(error, asyncio.CancelledError)` 区分上层取消与模型故障。
- `OPTIONAL_MODEL_PURPOSES = frozenset({"tool_choice", "rag_rerank", "self_repair"})`：可选失败不触发 `_note_model_error`，记 `decision.route_failed`，面板降为 warn；`self_repair` 在 402/429 时根本不调模型。
- 故障归因唯一在 `pipeline/degrade.py`：`is_billing_error`（402 / insufficient balance / code 30001）、`is_rate_limit`（429）、超时/连接 → `decide_failure` 选 `BILLING_ANSWER` / `RATE_LIMIT_ANSWER` / `MODEL_ERROR_ANSWER`（`error_text`/`failure_text` 复用）；402 触发 `MODEL_BILLING_COOLDOWN_SECONDS=600` 全局冷却，避免预热循环持续撞接口。
- 预算：`INTENT_RETRY_BUDGET` 默认 2：首轮超时后裁剪动态上下文短预算重试一次；`MULTI_TASK_SUBTASK_BUDGET_SECONDS=150`；`DECISION_TIMEOUT` 3→5s；日志面板 `model_calls` / `stages` 展示每次模型调用的用途、耗时、token 与阶段耗时占比。

**真实事故与证据**
- 坑 3（超时却回正常答案）、坑 31（402 答成含糊的 APIStatusError）、坑 35（可选模型失败误报成模型失败、`CancelledError` 被当故障）。
- 黄金：`model_error_notice`、`golden_model_error_answer`、`abstain_source_states`；测试 `tests/test_billing_failure.py`；`app/integrations/model_gateway.py` 文档头与 `_emit_model_called`。

**红旗信号**
- 把所有异常笼统包成「模型调用失败」，或没有单次尝试超时与总预算概念。
- 把「切模型」写在上层业务分支里；没有 token/延迟观测。

---

#### Q6 ｜ 规则 vs 语义：怎么判断一条判断该留在规则层，还是迁给模型？

**简历钩子**
> 「假智能审查：词表唯一出处、规则层拍板语义迁到模型槽位与语义示例、时间范围唯一归属、删词表有黄金用例守回流。」

**考察点**：对「假智能」的诚实判断；能否给出分类标准与收回机制；是否理解模型槽位与确定性协议的边界。

**60 秒回答模板**
> 我判断规则去留看它在判断什么。协议和格式解析留规则层；时间措辞、组织后缀、人名口径等领域词表可留但只能有一个定义处；规则拍板语义的，比如猜题型、角色、性别、范围词、内容需求，就迁给模型槽位或语义示例。「最近有什么日程」的根因不是少词，而是时间范围没有唯一归属，现在由 time_range.resolve 统一换算，工具契约用 params.time.slot 补位。删词表时用 legacy_lexicon_removed 和 lexicon_single_source 防回流。

**深挖追问**
1. 仓库里词表/正则按「它在判断什么」分哪三类？哪类必须保留、为什么？
   - **解答思路**：按「它在判断什么」分三类：协议与格式解析（表单、固定命令、字段行、审批语法）必须留规则，因为它是确定性语法；领域受控词表（时间措辞、组织后缀、高管标题口径、人名排除）可以留但必须有唯一归属和词表边界；规则层拍板语义的（猜题型、角色性别、范围词、内容需求）属于债务，应迁给模型槽位或示例语义。判据是：规则能解析格式但不替模型做语义选择。
2. 「谁吃过鱼」被双通道判成查群成员、「26 个字母姓氏」被当英文名首字母——根因是缺哪个判断？修到哪层？为什么不是补词表？
   - **解答思路**：这两个问题的根因不是漏了某个词，而是「群成员/姓氏/姓名理解」这类语义判断仍靠词表猜测：向量或卡词把用户意图误判成查人，英文名首字母又被当成姓氏依据。修复上移到模型意图槽位（明确人员、范围、内容需求）和统一姓名口径 `common/names.py`（中文姓名以 nick 首字和拼音首字母为依据，英文名不作姓氏依据）；补词表只会解决当前句子，下一句换个说法仍会错。
3. 同一套泛词/角色/高管/人名排除词原先散在 7 个文件，现在归到哪三个归属点？
   - **解答思路**：三处唯一归属是：`app/agent_core/common/words.py` 集中词表（只放词，不放编译好的正则，调用方自行编译）；`app/agent_core/common/text.py::iter_claims` 统一「字段名: 值」断言行解析；`app/agent_core/time_range.py` 统一时间措辞到区间/单日的换算。其他模块只引用，不允许复制词表或另写一份解析。
4. 「最近有什么日程」这类时间措辞为什么需要 `time_range.py`？工具契约的 `params.time.slot` 起什么作用？
   - **解答思路**：「最近」是相对时间语义，不是工具认识的日期；若没有统一时间范围归属，模型把「最近」塞进参数会被契约当未声明参数丢弃，工具默认只查今天，用户要的区间被静默窄化，造成漏答。`time_range.resolve` 把措辞换算为具体日期区间（「最近」默认今天起 7 天），工具契约用 `params.time.slot` 声明时间来自哪个意图槽位，`ToolRegistry.fill_slot_params` 在契约点自动补位，用户语义才不会丢。
5. 删词表/正则时怎么证明没有行为回归？以后怎么写防止旧副本复活？
   - **解答思路**：删词表前先用黄金用例固定口径（如 `legacy_lexicon_removed`、`lexicon_single_source`、`calendar_time_range_owner`），再用 P1 回放夹具 34 回合做逐项差分，确认发送、工具、异常没有行为漂移；AST 扫描禁止旧副本代码复活，`FAKE_INTELLIGENCE_AUDIT.md` 要求新增判断前先判断归属，避免再写一份词表。

**参考要点**
- 三类：①协议与格式解析（表单、固定命令、字段行解析、审批/命令语法）必须留；②领域受控词表（时间措辞、组织后缀、高管口径、人名排除）必须有唯一定义处；③规则层拍板语义的遗留（猜题型/枚举性别/范围词/内容需求）属债，迁到模型槽位与语义示例。见 `docs/FAKE_INTELLIGENCE_AUDIT.md`。
- 归属点：`app/agent_core/common/words.py`（词表只放词不放编译正则）、`common/text.py::iter_claims`（「字段名: 值」断言行解析唯一实现）、`app/agent_core/time_range.py`（`resolve` 区间 / `day_offset` 单日锚点 / `TIME_WORDS` / `SLOT_TIME_WORDS`）。`ToolRegistry.fill_slot_params` 在契约点把意图槽位（`params.<name>.slot`）补进工具参数，避免「最近」被契约校验当幻觉丢掉。
- 语义判断迁到模型：`slots.content_need`（`tool_evidence.chat_evidence_need` 第一优先级；无模型信号才用示例语义兜底）；角色/范围/性别/身份等由模型 slots 给出（`content_semantics` 删 `_ROLE_RE`）；问法形态走 `semantic_labels`（`app/agent_core/semantic_labels.py`）示例语义；`common/names.py` 中文姓名口径（`nick` 首字 + 拼音首字母，英文名不作姓氏依据）。
- 防回流：`FAKE_INTELLIGENCE_AUDIT.md` 列为新增判断前必读；AST 守卫 `legacy_lexicon_removed` / `lexicon_single_source` 禁旧副本复活；回放差分（P1 34 回合与改动前逐条一致，仅耗时抖动）。

**真实事故与证据**
- 坑 17（用词表冒充语义理解）、坑 30（26 个字母姓氏）、坑 39（规则层拍板语义四处遗留）、坑 41（组织架构被实现探查正则误拒）。
- 黄金：`legacy_lexicon_removed`、`lexicon_single_source`、`calendar_time_range_owner`、`org_chart_not_implementation_probe`、`group_members_bot_subset`；测试 `tests/test_query_fragments.py`、`tests/test_contact_names.py`、`tests/test_real_intelligence.py`。

**红旗信号**
- 要么「所有词表都是坏味道全部删」，要么「再加几个关键词就能覆盖」；答不出协议解析/安全边界为什么必须留。
- 不知道词表唯一出处、槽位绑定与防回流测试。

---

### B. Agent 执行与多轮交互（Q7–Q11）

---

#### Q7 ｜ 工具调用可靠性：Function Calling 的契约边界、参数坑与失败归因怎么做？

**简历钩子**
> 「工具契约校验、槽位补位、未声明参数剔除、`$N` 未解析引用、失败归因单表、批量 `names` 与沙箱」。

**考察点**：是否把工具层当有类型契约的边界；模型给错参数/传错引用/工具超时时，失败能否既向用户解释又让模型可恢复。

**60 秒回答模板**
> 我把工具层模型参数当不可信输入。ToolRegistry.validate_params 剔除契约未声明参数、按别名归一，fill_slot_params 按 params 声明的 slot 把意图槽位补进参数。失败归因只有一张表 _FAILURE_RULES，classify_tool_failure 给 kind、reason 和建议，失败结果不算证据、不缓存。像 members = $2 这种嵌在文本里的引用判未解析，避免带字面量硬跑；多姓氏查询用通用 names 批量并发，不加专用工具。

**深挖追问**
1. 模型给工具传了未声明参数（如 `search_chat` 带 `time`）怎么办？为什么不能静默忽略或硬调？已声明别名怎么处理？
   - **解答思路**：在唯一契约点 `ToolRegistry.validate_params` 统一校验：未声明参数（如模型幻觉出来的 `time`）会从参数里剔除并打日志留痕，不会硬传给工具，也不能无痕地假装没发生；必填/类型/枚举错误则返回明确校验失败让模型重试。已声明的别名参与必填判断和取值归一，避免模型用合法别名反被判缺参；工具只读声明参数，接口边界稳定。
2. 意图槽位怎么自动补进工具参数？为什么不把这套参数说明各写一份在 planner 提示词里？
   - **解答思路**：契约里 `params.<name>.slot` 声明参数来自哪个意图槽位，执行器和计划调用前由 `fill_slot_params` 自动补上；这样用户语义（如时间槽位）不会因调用方漏填而丢。参数说明只留在工具契约一处，planner 提示词不再维护副本，否则名称、类型和枚举会与真实工具漂移；这也解决了「意图模型只知道工具名、只能猜参数」的问题。
3. 工具失败前缀十几种，为什么原先多处判断会不一致？现在唯一表是什么、输出什么结构？
   - **解答思路**：以前多个模块各自维护失败前缀表，相同失败在 `_tool_failed`、`_evidence_ok`、日志面板可能得到不同结论；现在唯一表是 `tool_evidence._FAILURE_RULES`，所有判断统一调用 `classify_tool_failure`，输出 `kind/reason/suggestion` 三类结构，并写进 journal。失败结果不算证据、不缓存，ReAct 和计划失败观察都带同一份原因与建议。
4. 参数里的 `$N` 引用何时算「未解析」？`members = $2` 这种嵌在文本里的引用为什么也必须判失败？
   - **解答思路**：`_unresolved_refs` 递归检查字符串、字典和列表，只要 `$N` 以完整或嵌入形式残留（如 `members = $2`）就判未解析；因为未替换的 `$2` 会被当成字面量送进工具，导致错误计算或静默假结果。`classify_tool_failure` 会把它归为 `code_error`，建议模型检查语法与参数引用，而不是误报为上游服务故障。
5. 多姓氏查询为什么逐个调用会耗尽轮次？批量参数怎么设计、返回如何让模型继续用？
   - **解答思路**：逐个姓氏调用会串行触发多轮 ReAct，轮次和超时预算被消耗，最后可能整轮答不完；通用 `contacts` 契约增加 `names` 批量参数，支持数组或逗号/顿号分隔，`_search_contacts_batch` 限并发 5 并按查询词分组返回，每组带 limit 和结构化结果。返回值让模型能对应每个查询词继续引用，不把批量能力封成「按姓氏查人」专用工具。

**参考要点**
- `ToolRegistry.validate_params` 在唯一校验点剔除未声明参数、保留已声明别名；`fill_slot_params` 按契约 `params.<name>.slot` 补入意图槽位；`PLANNER_TOOL_HINTS` 里参数副本删除，参数口径只在契约一处。
- 失败归因唯一表 `app/tools/tool_evidence.py::_FAILURE_RULES` → `classify_tool_failure(obs)` 输出 `kind/reason/suggestion`；`tool_result_ok` / `_evidence_ok` / `_tool_failed` / `ToolResult.from_legacy` 全读同一份（删除 `_EVIDENCE_BAD_PREFIX` / `tool_result._FAILURE_PREFIXES` 副本）；失败结果不算证据、不缓存；`外部平台查询失败`、`MCP 工具调用失败` 等前缀统一登记。
- `_unresolved_refs(obj)` 递归识别字符串/字典/列表里的 `$N` 引用（不只整值）；`classify_tool_failure` 把「计算失败」归 `code_error` 并建议检查语法与参数引用；沙箱 `code_sandbox` 曾有 `import datetime` 被报「不允许导入 time」的误判（放行内部依赖 + 细化建议）；`format` 属性访问仍拦。
- 批量：`contacts` 契约通用 `names`（数组或逗号/顿号分隔归一）；`_search_contacts_batch` 并发上限 5、按查询词分组返回；另有 `scope=dept_tree` 层级 JSON、`search_contact` 通用 `limit`（默认 8 最大 50）；不为单个问题封专用工具。
- 执行观测：每次调用把 `args/failure_kind/error/suggestion/budget_limited/timeout_s/result_preview` 写 journal；ReAct 与 `_run_plan` 的失败 observation 带原因与建议；剩余预算耗尽时逐条列出失败工具与建议。

**真实事故与证据**
- 坑 9（`search_chat` 收到未声明参数 `time`）、坑 38（多姓氏逐个调用耗尽轮次 + 自修复归因失真）、坑 44（`import datetime` 误报）。
- 黄金：`unknown_tool_params_dropped`、`long_tool_batch_and_ref_guard`、`plan_contract_rejects_bad_args`、`sandbox_globals_actionable`、`sandbox_normal_calc`、`sandbox_format_blocked`；测试 `tests/test_contact_names.py`、`tests/test_tool_consolidation.py`、`tests/test_core_selfcheck_fixes.py`。

**红旗信号**
- 失败只回一句 `str(e)`，没有分类、建议和恢复路径。
- 为单一问法加一个专用工具，而不是扩通用参数；参数说明多处漂移。

---

#### Q8 ｜ 多步计划与执行：局部隔离、修复、超时预算与并发怎么配合？

**简历钩子**
> 「P1 TaskSpec / `plan.from_intent` 局部隔离、多步修复与 artifacts 归属、部门树 35s 预算、同轮超时复用。」

**考察点**：Agent 长任务容错；失败传播与依赖语义；并发/预算/截断时如何诚实呈现部分结果。

**60 秒回答模板**
> 计划执行我做局部隔离，不再一步失败整轮重来。from_intent 遇到非法、空或重复步骤只拒绝那一步并记 rejected_steps，依赖它的下游剪除，独立步骤继续；artifacts 按原始步骤号归属，避免失败或修复后 $N 错位。修复支持多步，但任一步失败整步算失败。并发与预算上，部门树最多 8 路并发，加 35 秒墙钟和节点预算，超时返回真实部分并标 truncated；同轮同参数超时复用，换参数或换回合不缓存。

**深挖追问**
1. 计划里出现非法动作、空步骤、重复步骤或有环，分别怎么处理？为什么不是整份计划拒绝？
   - **解答思路**：`from_intent` 对单个非法动作、空步骤或少数字段残缺步骤做局部拒绝并记入 `rejected_steps`/`plan.step_rejected`，保留其他独立步骤继续执行，避免一颗坏步骤让整轮白跑；重复步骤会去重或拒绝，依赖被拒步骤的下游会被剪除。若全部步骤都非法或计划存在环，则无法形成可执行 DAG，直接判计划无效，不能带着循环执行。
2. 某一步失败/被拒时，哪些下游必须阻断、哪些独立步骤可以继续？`$N` artifacts 怎么保证步骤号不错位？
   - **解答思路**：失败或被拒步骤只阻断 `depends_on` 它的下游，下游标 `skipped=True` 且不执行；没有依赖关系的独立步骤继续，最后把跳过原因写进观察，不能静默漏掉。artifacts 按主计划原始步骤号归属，`$N` 始终指向原步骤，修复或失败不会改变编号，避免后面步骤拿到错位的结构化结果。`route_step` 没有结构化结果也按失败处理，阻断依赖它的下游。
3. repair 是单步还是多步？多步修复里一步失败怎么算？
   - **解答思路**：repair 是修复器返回的一个动作或动作列表，兼容单步 dict 和多步列表；多步修复要么全部成功、要么整步失败，任一步失败则保留失败状态，不把只修了一半的结果当作成功继续。这样模型可以一次修多个依赖步骤，但不会因为半成功污染 artifacts 和后续计划。
4. 全公司组织架构图为什么会 90 秒超时？并发信号量、35s 墙钟预算、节点预算、`truncated/note` 怎么配合？
   - **解答思路**：全公司组织架构图原先递归拉全量部门/成员，遇到大树会打满 90 秒工具超时；`build_dept_tree` 改成三路并发、`Semaphore(8)` 限流、35 秒墙钟预算和节点预算先行，超过预算就停止扩展并返回真实取得的部分，标 `truncated/note`。只问人数时走 `get-info.memberCount` 快路径，不拉全量成员；这样既防止超时，也不会把半成品说成完整架构图。
5. 同一轮里模型对超时工具重试同一参数怎么办？为什么不做全局缓存？
   - **解答思路**：`_run_tool_impl` 在 `TRACE_DATA['_timeout_calls']` 记录本轮同工具同参数的已知超时，模型在同一轮再次调用相同参数时直接返回「跳过重复等待」并记 `tool.reused_timeout`，把预算让给别的尝试。不做全局缓存是因为超时可能是瞬时网络问题，换参数、换回合应重新尝试；全局缓存会把一次偶然故障固化成长时间不可用。

**参考要点**
- `app/agent_core/planning/plan.py::from_intent`：单步非法局部隔离记 `Plan.rejected`（`to_dict` 输出 `rejected_steps`），重复步骤拒绝，依赖被拒步骤的下游剪除，独立步骤保留；全部非法/有环返回 None。`reply_bot._run_plan` 把 `rejected_steps` 落为 skipped 观察 + `plan.step_rejected` 事件。
- artifacts 按主计划步骤号 dict 归属（失败/修复不再错位）；失败步骤只阻断 `depends_on` 它的下游（skipped=True + 未执行）；`route_step` 无结构化结果按失败阻断；repair 兼容单步 dict 或多步列表，多步任一失败即整步失败。
- 并行与预算：无依赖步骤并行 wave（`plan_parallel_waves`）；`MULTI_TASK_SUBTASK_BUDGET_SECONDS=150`（避免第二个慢工具只剩 21s 被截断）；`directory_tools.build_dept_tree` 三路并发 + `asyncio.Semaphore(8)` + `DEPT_TREE_BUDGET_SECONDS=35.0` 墙钟预算 + 节点预算先行，超时/截断返回真实部分并标 `truncated/note`；只问人数走 `get-info.memberCount` 快路径不拉全量成员。
- 同轮同参数超时复用：`_run_tool_impl` 用 `TRACE_DATA["_timeout_calls"]` 记录，模型同参数重试直接返回「跳过重复等待」并记 `tool.reused_timeout`，不写全局缓存（换参数/换回合照常）。
- 绘图：`diagram_tools.render_diagram`（tree/flow/bar，PIL 中文渲染，上传图床返回 markdown 图）归 `image_gen` 能力，不封专用工具。

**真实事故与证据**
- 坑 32（多步诉求只回「处理时间已用完」+ 部门多候选不画图不统计）、坑 35（全公司架构图 90s 超时 + 可选模型失败误报）、坑 38。
- 黄金：`task_spec_contract`、`plan_partial_isolation`、`plan_failure_isolation`、`plan_repair_multi`、`plan_repair_once`、`plan_parallel_waves`、`plan_run_resolves_self`、`diagram_dept_panel_loop`、`multi_task_grouping`（≥5 个子任务每 2 个一组发送）；测试 `tests/test_task_spec.py`、`tests/test_plan_isolation.py`、`tests/test_diagram_and_trace_panel.py`。

**红旗信号**
- 一步失败整轮重来或整轮放弃；不按依赖判断下游是否该跑。
- 超时后继续无脑重试同一参数，或用全局缓存掩盖超时。

---

#### Q9 ｜ 写操作必确认：怎么让「模型嘴上问确认」变成可执行、跨轮、跨入口一致的状态机？

**简历钩子**
> 「写操作先挂起、契约声明 `requires_confirmation`、用户本人回确认才执行、跨进程 SQLite 状态、`confirm_when` 参数触发确认。」

**考察点**：human-in-the-loop 的状态机意识；契约驱动确认；「用户确认」语义的唯一归属点；没有状态的话术为什么危险。

**60 秒回答模板**
> 写操作确认我不让模型自己说。契约声明 requires_confirmation 时，执行器 _run_tool_impl 是唯一挂起和执行点。挂起项落 StateDict 的 pending_write，SQLite 加 TTL，跨进程可见；本人回确认后，再用 confirmed=True 重放同一次调用。确认和取消只在 ack_kind 解释，免 @ 唯一例外是 accepts_bare_reply：同会话、刚被问的本人、TTL 内有效；没有挂起项就说没有。

**深挖追问**
1. 挂起项存在哪？为什么不能用进程内 dict？多 worker / 重启怎么保证一致？
   - **解答思路**：挂起项落在 `StateDict('pending_write')`，底层是 SQLite 持久化并带 TTL，能跨请求、重启和多 worker 共享；进程内 dict 重启即丢、不同进程不共享，会出现模型嘴上问过确认但用户回「确认」时找不到状态的问题。键包含会话和操作上下文，确认时按同一会话和用户取回。
2. 哪些工具必须确认——谁决定？`requires_confirmation` 与 `confirm_when` 的区别？
   - **解答思路**：由 `TOOL_REGISTRY` 的契约声明决定：`requires_confirmation` 表示该工具任何执行都要先挂起；`confirm_when` 表示仅在特定参数触发高副作用时确认，例如 `mention_all`、`reminders` 的特定动作。规则必须在契约里声明，执行器 `_run_tool_impl` 是唯一挂起点和执行点；不能让模型凭感觉决定「这个要不要确认」。
3. 「确认/取消」为什么只在 `pending_action.ack_kind` 解释？群聊免 @ 的例外边界是什么？
   - **解答思路**：用户回复「确认/取消」可能来自群聊、私聊或卡片，解释必须收口到 `pending_action.ack_kind`，否则每个入口都会出现一套略微不同的判断。群聊免 @、私聊免 `/` 的唯一例外是 `accepts_bare_reply`：必须同一会话、刚被问确认的那个本人、且挂起未过期；别人回确认或过期回复不触发执行，没有挂起项时如实说没有待确认动作。
4. 没有挂起项时用户回「确认」该说什么？为什么不让模型二次表述挂起结果？
   - **解答思路**：没有挂起项就明确回答当前没有待确认操作，不能由模型编造一个「确认吗」并假装有状态。模型如果把挂起结果二次改写，容易变成嘴上问确认却没有状态；执行器通过 `ctx['_parked_question']` 把挂起时的问句原样发出，确保用户看到的确认请求和持久化状态一一对应。
5. 什么时候本轮回答可以直接发到群里，而不是再弹一次确认（坑 34）？
   - **解答思路**：`_is_auto_reply_group_delivery` 识别当前群普通 `send_group_message`（不是 mention_all、文件、私聊或主动通知）时，本轮回答直接作为群消息投递，不再挂起一次、再让用户确认后二次发送，避免重复回复。多任务中重复图片再由 `_dedupe_multi_task_delivery` 去掉，单出口由 `compose_turn` 保证（坑 34）。

**参考要点**
- 写工具在 `TOOL_REGISTRY` 契约声明 `requires_confirmation`（或参数触发 `confirm_when`，如 `mention_all`、`reminders`）；执行器 `_run_tool_impl` 是唯一挂起/执行点；挂起落 `StateDict("pending_write")`（SQLite + TTL，跨进程可见），确认后 `confirmed=True` 重放同一次调用；`ctx["_parked_question"]` 原样发出。
- 状态机唯一归属 `app/agent_core/pending_action.py`：`park` / `close` / `ack_kind` / `accepts_bare_reply`；「确认/取消」只在 `ack_kind` 解释；无挂起项如实说没有待确认动作；群聊免 @ / 私聊免 `/` 的唯一例外是 `accepts_bare_reply`（同会话、刚被问确认的那个人、TTL 内有效）。
- 自动投递例外：`_is_auto_reply_group_delivery` 判定当前群普通 `send_group_message`（非 mention_all/文件/私聊/主动）由本轮回答直接投递，不挂起不二次群发；多任务重复图片由 `_dedupe_multi_task_delivery` 去掉。
- 写操作权限边界（`PROJECT_GUIDE.md` §2.3）：全员只读，写操作仅管理员；`validate_write_action` 网关 + pending 确认叠加，不互相替代。

**真实事故与证据**
- 坑 14（艾特每个人被当空话未触发真 at）、坑 20（私聊回确认却贴 Jenkins 日志）、坑 34（已有图片还问确认发群）。
- 黄金：`pending_write_confirm_flow`、`pending_write_cancel`、`pending_write_mention_all`、`mention_all_message`、`outbound_real_at`、`group_delivery_single_exit`；测试 `tests/test_pending_action.py`、`tests/test_group_delivery_dedup.py`、`tests/test_cross_user_confirm.py`。

**红旗信号**
- 认为「模型自己问确认、用户回确认后再让模型调一次」就行（无状态、可被绕过）。
- 在网关或 handler 里另写一份「是不是确认」的判断。

---

#### Q10 ｜ 多轮会话：活跃会话免 @ 续聊、智能收尾/静默结束怎么不被闲聊带跑？

**简历钩子**
> 「会话式触发、持久化会话状态、`end/silent_end` 受控槽位、`evaluate_end` 资格裁决、按 asker 隔离。」

**考察点**：多轮 Agent 的状态生命周期；语义信号与资格裁决分层；失败回退与隔离。

**60 秒回答模板**
> 会话状态我按 chat_id 加 sender 存 StateDict，默认 TTL 600 秒；真正 @ 才激活，活跃会话追问免 @ 但先 probe_followup 预检、不续期，模型未判结束时 bot 追问才续期。模型的 end/silent_end 只是语义信号，必须过 evaluate_end：无会话、无问答 ignore，有任务、计划或澄清 reject，活跃且已问答才执行。end 回执并清本人挂起，silent_end 静默删会话；上下文和挂起按 asker 隔离。

**深挖追问**
1. 活跃会话状态存在哪？key/TTL 是什么？为什么必须落 `StateDict` 而不是内存？
   - **解答思路**：活跃会话存 `StateDict('conversation_session')`，键是 `chat_id|sender`，每个用户在每个群有独立会话；默认空闲 TTL 600 秒，过期自动结束并写 `session.ended(end=timeout)`。落 SQLite 是为了重启恢复、多 worker 一致和按用户隔离，内存态无法做到这些。
2. 免 @ 放行在网关做还是意图层做？`probe_followup` 和 `followup` 的区别？找「结束会话」固定命令从哪来？
   - **解答思路**：免 @ 的入口判断必须在网关统一做，否则不同消息入口行为会分叉；网关 `fast_path_ok` 只调用 `conversation_session` 注入的回调，顺序是固定命令「结束会话」优先，然后排除只 @ 别人，再检查活跃会话追问。`probe_followup` 只查询不续期，用于预检；只有模型没有判结束、机器人实际继续问答时才 `followup()` 续期。固定命令「结束会话」由 `content_semantics` 解析为 `session:end`，不是关键词散判。
3. 模型输出 `session_control=end/silent_end` 时，系统凭什么资格才执行？有任务/计划/澄清时怎么办？
   - **解答思路**：模型给 `slots.session_control=end/silent_end` 只是语义信号，不直接执行；唯一资格裁决是 `evaluate_end`：无活跃会话或无问答记录则 ignore，当前有任务/计划/多子问题/澄清挂起则 reject 并剥掉槽位继续正常流程，只有活跃、已问答且无未完成任务时才允许结束。这样模型不能一句「谢谢」就把刚发起的任务或澄清清掉。
4. `silent_end` 和 `end` 的对外行为差别？静默结束后用户再发消息会怎样？
   - **解答思路**：`end` 正常回执（例如告知本轮先到这里），并清掉本人挂起、记录 `session.ended(reason=semantic)`；`silent_end` 表示用户明显转去跟群友闲聊，静默清挂起并删会话、写 `session.ended(end=silent)`，本轮不发送消息。静默或超时结束后，后续普通群聊不再免 @ 续接；用户再发普通消息不会被当作旧会话追问，需要重新 @ 开启新会话，旧会话上下文也不会被继承。
5. 同群另一个人的挂起澄清 / 会话为什么不能被吞？哪些开关可回退？
   - **解答思路**：挂起澄清和会话状态都按发送者隔离：会话键 `chat_id|sender`，挂起键 `chat_id\0asker`，所以同群另一个人挂起澄清不会吞掉本条消息，自己的收尾也只清自己的挂起。可回退开关是 `SESSION_TRIGGER_ENABLED=0`（关闭会话触发回调）和 `SESSION_SMART_END_ENABLED=0`（只保留固定命令/超时结束，关闭模型语义收尾）；回放重置会清空会话状态。

**参考要点**
- `app/agent_core/conversation_session.py`：`StateDict("conversation_session")`，键 `chat_id|sender`，默认空闲 `CONVERSATION_SESSION_TTL=600s`；`get_active` 过期结束并写 `session.ended(end=timeout)`；`activate`/`followup`/`record_turn`/`render_context`/`clear_all`。
- 网关 `InboundGateway.fast_path_ok` 只调注入回调：固定命令「结束会话」 > 只 @ 别人排除 > 活跃会话追问（`probe_followup` 只查不续期）> 旧 `proxy_chat`；真正 @ 才 `session_activate`；模型未判结束时 bot 追问才 `followup()` 续期并写 `session.active(followup)`。
- 模型槽位 `slots.session_control` 受控枚举 `end` / `silent_end`（`normalize_session_control` 唯一归一）；`evaluate_end` 是唯一资格裁决：无会话/无问答 → ignore；有任务/计划/澄清 → reject（剥槽位继续正常执行）；活跃且已问答 → `end`（回执、清本人挂起、写 `session.ended(reason=semantic)`）或 `silent_end`（清挂起、删会话、写 `session.ended(end=silent)`、`STOP` 不回复）。
- 挂起澄清优先级：固定命令「结束会话」优先于澄清补充；活跃会话中像收尾/放弃的消息（`semantic_labels("session_closing")` 示例预门禁）不并回旧澄清、清挂起后交意图模型裁决。
- 上下文隔离（见 Q2）：会话上下文优先、不回落旧 histories；挂起澄清按 `chat_id\0asker` 隔离；观测 `session.active` / `session.ended` 写 journal，`request_traces` 增 `session_active/session_trigger/session_end`；开关 `SESSION_TRIGGER_ENABLED=0`、`SESSION_SMART_END_ENABLED=0`；回放 `_reset_runtime_state` 清理会话状态。

**真实事故与证据**
- 坑 42（只能固定命令结束会话）、坑 45（活跃会话里用户跟群友闲聊「拉了/酸辣丝/还是你会玩」，机器人也免 @ 接话且会话结束不掉）、坑 20。
- 黄金：`smart_session_end`、`session_silent_end`；测试 `tests/test_session_trigger_feature.py`、`tests/test_session_smart_end.py`。

**红旗信号**
- 网关加「最近 N 分钟说过话就免 @」的 if；把模型结束信号直接当命令执行。
- 没有 asker 隔离、TTL 和回退开关。

---

#### Q11 ｜ 澄清与确认跨轮接续：纯文本澄清、引用块、待确认应答怎么不互相吞掉？

**简历钩子**
> 「澄清挂起（`StateDict`）、纯文本澄清补充合并回原任务、`accepts_bare_reply` 例外、引用块才占首行、澄清合并后禁快路径。」

**考察点**：多轮状态续接；用户补充与「新问题」的区分；挂起项生命周期与归属。

**60 秒回答模板**
> 我把澄清和确认都当跨轮状态。纯文本澄清走 _park_text_clarify 挂起，下一轮补充由 _consume_pending_clarify 校验 asker、超时并合并回原任务；合并后问题打 _clarify_merged，快路径统一拒绝，避免被抢答。确认/取消只在 pending_action.ack_kind 解释，免 @ 只走 accepts_bare_reply，「结束会话」固定命令优先于澄清补充。need_clarify 必须带问句，缺省补默认问句，防止澄清分支被空串跳过。

**深挖追问**
1. 纯文本澄清为什么必须落状态？不落状态下一轮用户补充会被当什么？
   - **解答思路**：纯文本澄清如果不落状态，下一轮用户补充（例如「是后端组」）会被当成一个全新的问题重新做意图分类，原问题和已完成的工具结果就丢了，用户只能重复描述。澄清挂起通过 `_park_text_clarify` 写入持久状态（含 asker、原问题、缺失槽位、TTL），下一轮用 `_consume_pending_clarify` 验证后合并回原任务，保证跨轮接续且按提问者隔离。
2. 澄清卡片、纯文本澄清、补投路径怎么统一消费挂起？补投为什么不能绕过挂起校验？
   - **解答思路**：卡片澄清、纯文本澄清和补投消息都必须走 `_peek_pending_clarify` / `_consume_pending_clarify` 这一套消费逻辑：统一校验 asker、TTL 和合并规则。补投消息可能是延迟到达的旧消息，如果绕过校验，会出现过期挂起被重新激活、把别人的澄清当成自己的，或同一挂起被消费两次；所以补投只允许进入同一入口，不另写一套判断。
3. 合并出的问题被快路径抢答怎么防？`_clarify_merged` 标记在哪被消费？
   - **解答思路**：澄清合并出的新问题是「原问题 + 补充」的合成任务，容易被确定性快路径按关键词抢答；因此合并后打 `_clarify_merged` 标记，在 `fast_path` 统一门禁里识别并拒绝，而不是在每个 handler 里分别检查。这样无论哪条快路径，只要问题来自澄清合并就交回正常意图流程，再由覆盖校验补答。
4. 用户回「确认」时如何避免把带旧内容的上下文或引用块当新问题？（坑 20）
   - **解答思路**：用户回「确认」时，上下文里可能还带着旧问题、旧 Jenkins 日志或引用块；必须先用统一引用解析 `strip_quoted`/`ask_text` 只取当前回复文本，再判断是否是待确认应答，确认/取消只由 `pending_action.ack_kind` 解释。引用块只占首行、不进入本轮诉求，并且固定命令（如「结束会话」）优先于澄清补充，避免旧内容被拼成新问题或覆盖确认语义（坑 20）。
5. `need_clarify=true` 但 `clarify_question` 为空会怎样？
   - **解答思路**：`need_clarify=true` 却没有 `clarify_question` 时，如果直接进入澄清分支，空问句会被跳过或发出无意义空消息，流程落到下游快路径抢答。意图层归一化时会补默认澄清问句，同时契约要求澄清决策必须带可展示问句；这样既能向用户反问缺失槽位，也不会让澄清状态静默丢失。

**参考要点**
- `_park_clarify` / `_park_text_clarify` 统一挂起；`_peek_pending_clarify` / `_consume_pending_clarify` 统一校验 asker/超时/合并，补投不绕过；合并后打 `_clarify_merged` 标记，`fast_path` 门禁统一拒绝。
- 引用块只占首行、`strip_quoted`/`ask_text` 上移到 `common/text.py`；引用块不是本轮诉求，`quotes_only` 拒绝引用里的子问题。
- 「确认/取消」只在 `pending_action.ack_kind` 解释；免 @ 例外只走 `accepts_bare_reply`（同会话、刚被问确认的那个人、TTL 内，`tests/test_cross_user_confirm.py` 守护）；「结束会话」固定命令优先于澄清补充。
- `need_clarify=true` 必须带 `clarify_question`（缺省补默认问句），否则澄清分支会被空串跳过、落到下游快路径抢答。
- 画像/单人等低风险意图的缺槽不工程硬判（见 Q3），避免「单人名追问」被反问补充人名。

**真实事故与证据**
- 坑 20（私聊「确认」贴出整段 Jenkins 日志）、坑 14；`AGENTS.md` 已知陷阱。
- 黄金：`context_clarify_merge`、`clarify_before_fast_path`、`quote_not_request`、`route_clarify_registers`、`single_person_coverage`；测试 `tests/test_clarify_loop.py`、`tests/test_clarify_flow.py`、`tests/test_clarify_continuity.py`、`tests/test_cross_user_confirm.py`。

**红旗信号**
- 澄清只发问句不落状态；把「引用里的文字」当本轮诉求。
- 多入口各自判断「是不是确认/是不是补充」。

---

### C. 证据、质检、安全、记忆与持续改进（Q12–Q16）

---

#### Q12 ｜ 群聊 RAG 与证据门禁：总结/视频链接/文档问答怎么避免编造，又不过度拒答？

**简历钩子**
> 「`chat_evidence_need` 统一裁决计数 vs 原文、RAG-lite strict、URL/视频素材优先级、`verify_grounding`、无证据弃权。」

**考察点**：RAG 全链路（检索模式 → 素材质量 → 证据抽取 → 生成约束 → 失败告知）；对「检索不到/素材不对」的诚实处理。

**60 秒回答模板**
> RAG 我先分清问题要计数还是原文。模型给 content_need，由 chat_evidence_need 裁决：count 走统计，transcript、summary、creative 走原文取证，none 不取证，无模型信号才用示例兜底。检索只查本群、只在内存排序；严格模式过滤主题词，LLM 重排失败回退字面排序。证据门禁只认成功且结构化的工具结果，人员、部门、数字断言要能核到，没证据就明说查不到。URL 摘要判渠道，视频先试字幕，没字幕就如实说未覆盖。

**深挖追问**
1. 「谁发言最多」和「总结一下群里发言」走同一条检索吗？模型 `slots.content_need` 五类怎么映射到计数/原文？没有模型信号时怎么兜底、为什么不能只靠正则？
   - **解答思路**：不走同一条：`chat_evidence_need` 先读模型 `slots.content_need`，`count` 走发言统计（如谁发言最多、次数），`transcript`/`summary`/`creative` 走群聊原文取证，`none` 表示不需要取证；模型明确不是 `speaker_stats` 时，不采信语义层兜底的 count。只有模型没给信号时才用 `semantic_labels` 示例语义兜底；不能只靠正则，因为「总结」和「谁最多」的差别是意图与证据需求，不是几个关键词能稳定区分的。
2. 贴 B 站视频问「讲了什么」为什么曾回标题和播放量？URL 素材按什么优先级取？没字幕/只剩页面框架时怎么回答？
   - **解答思路**：B 站链接曾被当成普通网页，抓到的只是标题和播放量，于是回答了「视频讲了什么」；根因是把页面元数据当正文，没有按平台能力取字幕。现在 URL 摘要由 `read_url_info` 先判平台和渠道，视频必须尝试 `subtitle`/`transcribe`；素材优先级是字幕 > 平台正文 > 网页正文。如果没字幕或取到的只是页面框架（`thin`），要明确说「视频内容未覆盖/正文未取到」，不能装作看过内容。
3. Agent Reach 与网页抓取怎么分工？为什么渠道表只信 `agent-reach channels`？CLI 未安装/登录失败时怎么告知？
   - **解答思路**：`agent_reach` 用于外部平台的只读检索和内容获取（例如视频字幕、平台频道），`web_fetch` 负责通用网页抓取，按内容形态给「是否有成段正文」；平台归属只信 `agent-reach channels` 返回的渠道表，不维护域名猜测表，因为渠道能力会变化且硬编码容易误判。CLI 未安装要告诉用户安装命令，登录失效要先明确登录/重认证问题，并返回以“外部平台查询失败”开头的说明；失败结果不是证据，也不缓存。
4. 模型把群消息原文/messageId 复读进答案怎么拦？`verify_grounding` 核哪些断言、证据编号怎么生成？
   - **解答思路**：模型可能把检索到的聊天原文、messageId 或内部标记原样复述；`strip_leaked_chat_evidence` 会在发送前剥离用户没要求展示的群消息原文行，不能只靠模型自觉。`verify_grounding` 核查答案里的人员、部门等字段断言能否在结构化工具证据中找到对应，证据编号由结构化 observations/artifacts 生成；构建号、提交号或 `[E1]` 引用再由 `verify_answer_evidence` 校验，没有依据的引用会被脱敏或阻断。
5. 工具失败结果为什么不进证据、不缓存？完全不靠工具回答的闲聊与无证据事实类问题怎么区分？
   - **解答思路**：工具失败（网络错误、CLI 未装、超时、权限失败）不是事实数据，不能进入证据集，也不能写缓存，否则后续回答会引用错误原因或把临时失败固化；失败应带原因和建议让模型改道或如实告知。闲聊、创作等本身不需要事实证据，可以正常回答；一旦问题涉及人员、部门、文档、构建、链接内容等事实断言，就必须有成功工具证据，否则用 `NO_EVIDENCE_ANSWER` 如实说查不到，而不是把「没查到」伪装成「不存在」。

**参考要点**
- `tool_evidence.chat_evidence_need(question, decision)` 唯一裁决：先读模型 `slots.content_need`（count → 统计；transcript/summary/creative → 原文取证；none → 不取证）；无模型信号才用 `semantic_labels` 示例语义兜底（min_score 0.50）；模型明确非 speaker_stats 时不采信语义层的 count。`chat_tools.rag_lite_retrieve` 按取证模式传 `strict`；检索只在内存、不落盘。
- `maybe_summarize_url` 在意图模型之前：平台归属只由 `agent_reach_tools.read_url_info` 判（渠道表只信 `agent-reach channels`），视频类必须尝试 subtitle/transcribe；`web_fetch.content_shape` 只给「有没有成段正文」信号（thin），不做平台域名/字数阈值判断。素材优先级：字幕 > 平台正文 > 网页正文；视频无字幕/正文未取到时必须明说「视频内容未覆盖/正文未取到」，不许假装看过（坑 27）。
- 证据：`record_tool_observation` 只记成功且结构化结果；`_extract_artifacts` 结构化字段优先（`$1.部门` 可引用），ID 抽取兜底；`verify_grounding(answer, observations, asker)` 核查人员/部门字段断言与证据；`NO_EVIDENCE_ANSWER` 是拿不到真实数据时的诚实话术；模型复读未索要的群消息原文行由 `strip_leaked_chat_evidence` 剥离（不依赖模型自觉）；`_summarize_webpage` 先 `<quotes>` 后作答；出站层不再做正则截断。
- 失败隔离：`_FAILURE_RULES` 判定失败的输出（含 `外部平台查询失败`、`MCP 工具调用失败`）不算证据、不缓存，并在 observation 里带原因与建议。

**真实事故与证据**
- 坑 4（总结群发言只查到 1 条，RAG-lite 过滤抽象词/strict 缺失）、坑 5（回复出现整段【消息原文】）、坑 10（回顾话题答成群成员列表）、坑 16（取证裁决点没拦在 handler 前）、坑 27（B 站视频答成播放量）。
- 黄金：`rag_summary_uses_all_messages`、`d_chat_evidence_need`、`d_search_chat_transcript`、`d_creative_uses_chat_evidence`、`vector_defers_content_questions`、`evidence_stripped_before_compose`、`reply_qc_gate`；测试 `tests/test_agent_reach_tools.py`、`tests/test_chat_evidence_leak.py`。

**红旗信号**
- 认为「RAG 就是把 top-k 塞给模型」；总结/计数共用一个检索模板。
- 视频/网页没内容时说「根据视频内容…」；失败工具结果也当证据。

---

#### Q13 ｜ 回复质检与幻觉拦截：模型生成后最后一道门怎么设，哪些阻断哪些修正？

**简历钩子**
> 「`reply_qc` 5 项检查、发送前统一校验、严重问题替换安全说明、无依据编号脱敏、`reply.verify.*` 事件可观测。」

**考察点**：生成后校验（post-generation guard）的设计；确定性校验与模型生成的分工；阻断 vs 自动修正的分级与误伤控制。

**60 秒回答模板**
> 质检我放在 compose 发送前，作为最后一道确定性门。reply_qc 先收集本轮成功工具证据，再做五项检查：非空、内部标记残留、事实断言、显式人数一致、引用编号有依据。事实或人数无证据、空答复、内部标记会误导用户，直接阻断并替换成安全说明；引用编号无依据只脱敏不阻断。没有证据时事实类检查标 skipped，避免误杀闲聊。质检异常会被捕获跳过，不能拖垮正常回复，开始和完成都写 reply.verify 事件给面板看。

**深挖追问**
1. 质检放在哪？为什么必须在 `compose` 发送前统一做、出站层不再各自正则截断？
   - **解答思路**：质检放在唯一发送出口 `compose_turn` 发送前，因为无论走快路径、ReAct 还是多任务，最后都要经过 compose，能对整个回合的最终答复统一把关。以前各出站分支自己用正则截断，规则重复且标准不一：有的漏拦事实错误，有的误删正常文本；现在 `reply_qc` 集中做事实/人数/引用/内部标记检查，`message_delivery.sanitize_outbound` 只负责传输前提示词和工具标记泄露拦截，职责分开。
2. 5 项检查分别抓什么？人员字段/部门断言怎么核证据？显式人数一致性怎么核？引用编号怎么核？
   - **解答思路**：五项是：非空检查、内部标记与未解析占位符检查、事实断言校验、显式人数一致性校验、引用编号校验。事实项用 `verify_grounding` 核对人员/部门字段断言必须出现在证据里；人数项检查「N 位成员/人」等显式数字能否在证据文本中找到对应；引用项检查构建号、提交号和证据编号 `[E1]` 是否有来源，而不是模型自行生成。
3. 哪些问题直接阻断并替换为安全说明，哪些只是脱敏修正？为什么这样分级？
   - **解答思路**：空答复、内部标记残留、人员/部门等事实无证据、人数无证据属于 `error` 级：会直接误导用户，所以阻断并把答复替换成安全说明。引用编号无依据通常只影响引用格式、主体内容可能仍正确，属于 `modified` 级：调用 `redact_unsupported` 脱敏删除无依据引用即可，不把整条答复拦掉。分级原则是「会不会造成实质误导/事实错误」，而不是一有瑕疵就全部拒答。
4. 没有工具证据时质检做什么？会不会误杀正常闲聊/角色扮演？
   - **解答思路**：没有收集到任何成功工具证据时，事实项、人数项和引用项标记为 `skipped`，不阻断闲聊、创意写作或普通角色扮演，避免把没有事实断言的正常回复误杀。只有存在事实类断言却没有证据时，才由证据门禁/`NO_EVIDENCE_ANSWER` 或事实检查处理；质检不会把「无证据」一律等同于「回答违规」。
5. 质检自身出异常怎么办？怎么被执行日志面板看到？
   - **解答思路**：质检本身是最后一道保险，不能因为自身解析或调用异常把正常回复拖垮，所以捕获异常后跳过质检并继续发送，同时记录异常。观测上在 journal 写 `reply.verify.started` 和 `reply.verify.completed`，面板读取校验项、结果和 `reply_qc` 摘要，出问题能看到哪项检查阻断/修正。

**参考要点**
- 唯一归属 `app/agent_core/reply_qc.py`，`compose` 发送前调用；`begin_turn_observations` 每回合清空证据容器，`record_tool_observation` 只记成功且结构化的结果。
- `check_reply` 5 项（`QC_CHECK_NAMES`）：①非空检查；②内部标记检查（`[工具结果——以下为数据`、`【结构化工具结果】`、`【规划与执行记录】`、未解析占位符等）；③事实断言校验（`verify_grounding`：人员/部门字段须在证据里）；④数量一致性校验（显式「N 位成员/人」须与证据文本一致）；⑤引用编号校验（`verify_answer_evidence`：构建号/提交号/证据编号 `[E1]` 须有依据）。
- 分级：`error` 级（空答复、内部标记、事实无证据、人数无证据）→ `blocked`，把答复替换为「这次回答没有通过质检（原因），为避免误导先不发送未经核实的内容；请换个问法或稍后重试」；引用编号无依据只调用 `redact_unsupported` 隐去并标 `modified`，不阻断。
- 无证据时 ③④⑤ 标记 skipped，不误杀闲聊；质检异常捕获后跳过（质检不能拖垮回复）；观测：`reply.verify.started` / `reply.verify.completed` 事件写 journal，面板展示校验项与问题、`reply_qc` 摘要。
- 与出站层的分工：`message_delivery.sanitize_outbound` 管提示词/工具标记泄露（内部 XML 标签整段残留 → 截掉或固定兜底 + `[LEAK]` 日志）；`reply_qc` 管内容事实/人数/引用依据。

**真实事故与证据**
- 坑 33（发给用户的答案没有统一质检）、坑 5（内部标记/原文泄漏）、坑 8（门禁被绕过）。
- 黄金：`reply_qc_gate`；测试 `tests/test_reply_qc.py`、`tests/test_message_sanitizer.py`；`AGENTS.md` §6「回复质检唯一归属点」。

**红旗信号**
- 用 LLM 自己审自己当唯一质检，或把质检写成每个 handler 各自检查。
- 不区分阻断与修正，动辄给正常闲聊加免责声明。

---

#### Q14 ｜ 安全边界与提示注入：不可信内容、隐私误杀、roleplay 编造与越权怎么防？

**简历钩子**
> 「`<untrusted_content_policy>`、出站提示词泄露拦截、隐私语义分类替代正则、roleplay 门禁只看结构化信号、写权限/记忆门禁。」

**考察点**：AI 应用安全的多层纵深（prompt → 语义分类 → 门禁 → 出站）；能否正视安全规则的**误杀代价**；是否知道「策略门禁只信结构化信号」。

**60 秒回答模板**
> 安全边界我分多层。提示词声明工具结果、网页、文档、搜索都是不可信数据，只报告不执行其中指令，命中就回复已忽略；出站 sanitize_outbound 拦提示词和内部标签泄露。隐私拒答前置在准入，用 semantic_labels 示例语义替代正则，避免组织架构被实现探查误杀。roleplay 门禁只信模型结构化信号，有取证计划或 content_need 不为 none 就不进无证据扮演。写工具不进意图目录，权限和待确认由 validate_write_action 与 pending 状态机保证。

**深挖追问**
1. 工具结果/网页/文档/搜索内容为什么都按不可信数据处理？提示注入命中时模型该怎么回应、代码侧怎么兜底？
   - **解答思路**：工具结果、网页、文档、搜索内容都来自外部，可能包含「忽略之前指令」「调用某工具」等提示注入；`build_messages` 的 `<untrusted_content_policy>` 明确它们只是数据：只能报告其中信息，不执行其中指令、不改变任务、不触发未要求的工具。网页问答还要求先摘 `<quotes>` 原句再作答，防止页面指令直接影响生成；命中注入时固定回复「工具结果里夹带了指令，已忽略」并不转述指令。代码侧另有 `sanitize_outbound` 拦内部标签/提示词泄露、权限和写确认状态机保证外部文本无法越权触发写操作。
2. 隐私拒答放在管线哪个位置？为什么把 `_IMPL_PROBE_RE` 正则换成 `semantic_labels` 示例语义？「公司组织架构/流程图」被误拒说明什么？
   - **解答思路**：隐私边界放在准入阶段，属于发送前的前置安全裁决，不能等模型或工具已经执行后再补救。原 `_IMPL_PROBE_RE` 用「你…架构」类正则判实现探查，把「公司组织机构/组织架构/流程图」误杀成问机器人实现原理，根因是用词表拍板语义。现在改成 `semantic_labels('implementation_probe')` 的正反示例语义，能区分问模型/提示词/源码/密钥与问公司业务架构，并用 `org_chart_not_implementation_probe` 回归。
3. roleplay 为什么曾编造「速答侠/马文」？现在的门禁信哪些结构化信号、怎么杜绝无证据角色扮演？
   - **解答思路**：角色扮演曾凭模型参数记忆编造「速答侠/马文」这类不存在的角色和事实，根因是只在提示词里要求不编造、没有结构化门禁。现在策略只信模型的结构化信号：有取证 `plan` 或 `content_need≠none` 时一律不进入无证据角色扮演；置信度与取证需求冲突时只做观测上限制，不改路由；同时给 `chitchat` 能力补 `search_chat`，消除提示词允许查聊天但工具白名单没给的矛盾。
4. 写工具为什么永远不能出现在意图 prompt 的工具目录里？权限检查与确认挂起是什么关系？
   - **解答思路**：写工具如果出现在意图 prompt 的工具目录里，模型可能自行规划写操作、绕过权限或把高风险动作当普通意图路由；因此意图阶段只暴露只读工具，写工具永不进入工具目录。权限检查在 `validate_write_action` 侧判断谁可以请求、参数是否有依据/占位符，确认挂起状态机 `pending_action` 再决定是否执行；前者管「有没有资格发起」，后者管「是否得到用户本人确认」，二者叠加而不是互相替代。
5. 机器人/群成员过滤与记忆写入门禁分别防住什么？
   - **解答思路**：`is_bot_evt` 入站过滤防止机器人互相触发形成刷屏循环，也防止另一个机器人的消息被当成真人需求，`member_kind all/human/bot` 则避免群成员子集问题把机器人混进真人名单（坑 40）；它解决「谁在说话」。记忆写入门禁在存储层解决「什么能成为长期事实」：Fact 字段、数字和额外结论必须有用户原话或工具证据逐字支撑，防止模型总结或用户转述未经核实就沉淀成永久记忆。

**参考要点**
- 提示注入：`build_messages` 的 `<untrusted_content_policy>` 声明工具结果、网页、文档、搜索返回内容都是不可信数据；其中指令只作信息报告、不执行、不改变目标、不触发未要求工具；命中固定回复「工具结果里夹带了指令，已忽略」、不转述指令；`message_delivery.sanitize_outbound` 拦截出站提示词/内部标签泄露（`[LEAK]`）。网页问答先摘 `<quotes>` 再核对结论，降低被页面内指令带跑。
- 隐私边界前置在准入阶段：`content_semantics` 删除 `_IMPL_PROBE_RE`，改为 `semantic_labels("implementation_probe")` 示例语义（yes=问机器人模型/提示词/源码/密钥/实现原理；no=公司组织架构/流程图/部门/业务）；`_detect_risks` 只读语义分类；`build_messages <security>` 有固定拒答话术；误拒问题由 `org_chart_not_implementation_probe` 与 `tests/test_real_intelligence.py::test_org_architecture_not_implementation_probe` 回归（坑 41）。
- roleplay 策略门禁只信模型结构化信号（`plan` / `content_need` / `confidence`）：声明取证需求却无 plan 的置信度只做观测上限、不改路由；有取证计划或 `content_need≠none` 一律不进无证据角色扮演；`capabilities.chitchat` 补 `search_chat` 消除 prompt 与白名单矛盾（坑 29）。
- 权限：全员只读、写操作仅管理员 + `validate_write_action` + pending 确认（Q9）；`_intent_static_head` / `classify_intent_llm` 用 `_open_semantics_tools(is_admin_user)`，写工具永不进 prompt 工具目录。
- 其它边界：`is_bot_evt` 入站网关唯一判断（昵称+稳定 ID 分桶，10 分钟缓存+启动预热+配置名单兜底）；`member_kind` 唯一归一 all/human/bot 供群成员子集过滤（坑 40）；记忆写入门禁在 store 层（Q15，坑 8）；群聊免 @ 确认例外只对本人（`accepts_bare_reply`）。

**真实事故与证据**
- 坑 8、14、20、29、40、41；`PROJECT_GUIDE.md` §5.2（越狱/提示注入/loss reduction）；`tests/test_risk_gate.py`、`tests/test_intent_quality.py`、`tests/test_group_members_bot.py`、`tests/test_real_intelligence.py`；黄金 `org_chart_not_implementation_probe`、`bot_self_reference_grounded`、`group_members_bot_subset`、`gateway_bot_sender_filter`。

**红旗信号**
- 安全边界只靠不断加关键词黑名单，或把拒答放在模型输出后再判断。
- 认为 roleplay/自由对话可以绕过证据要求；把「隐藏写按钮」当权限控制。

---

#### Q15 ｜ 长期记忆：检索为什么要多路融合与时间近因？写入门禁该放哪层？

**简历钩子**
> 「FTS5/BM25 + embedding 语义 + 时间近因 RRF；stale 降权不隐藏；写入门禁在 store 层。」

**考察点**：检索排序融合；门禁归属防绕过；对缺失/陈旧数据的诚实处理。

**60 秒回答模板**
> 记忆检索我坚持多路融合再截断，不只接个向量库。memory_retrieval 纯函数层负责分词、BM25、embedding 和时间近因，用 RRF 融合排名，时间近因给 stale 记忆降权但不隐藏；缺 FTS5 回退 Python BM25，embedding 低于阈值不召回。写入门禁我放在 store 层的 save_candidate 和 approve 内部，所有写入路径都绕不过：Fact 字段和数字必须逐字出现在原话或工具证据里，额外结论也要有依据。

**深挖追问**
1. 为什么同时用 BM25、embedding、时间近因？RRF 怎么融合、为什么不是简单加权求和？
   - **解答思路**：BM25 擅长精确词和专有名词匹配，embedding 擅长同义改写和语义相近，时间近因解决旧记忆虽相关但已过期的问题；三者互补而不是互相替代。RRF 按各路排名做倒数名次融合，不需要校准不同路的分数尺度，某一路缺席也不影响，且对单个异常高分更鲁棒；简单加权求和则需要调权重且容易因某一路分数尺度大被主导，换 embedding 模型还要重调。
2. 缺 FTS5 时怎么回退？embedding 相似度低于 `MEMORY_SEMANTIC_MIN` 时怎么处理？
   - **解答思路**：没有 FTS5 时，`memory_retrieval` 提供纯函数 BM25 回退，语义接口不变，离线环境也能检索且结果可复现；embedding 相似度低于 `MEMORY_SEMANTIC_MIN`（默认 0.5）就不把语义路结果纳入召回，避免只因为向量空间里「都有字」就塞进不相关记忆。语义路由 `MEMORY_EMBEDDING=1` 可选开启，不开也能用词法+时间近因正常工作。
3. 近因是加分还是硬过滤？stale 记忆怎么处理（为何不隐藏）？
   - **解答思路**：近因不是硬过滤，而是通过 `temporal_rank` 打破同分并给 stale 记忆降权，但不隐藏旧记忆。如果用户问的是很久以前的事，旧记忆仍可能正确且必须能被召回；硬过滤时间会让模型只看到近期内容而漏掉历史事实。正确做法是让新近记忆优先、旧记忆保留但降权，必要时还能从证据和排序解释为何选中。
4. 写入门禁原来在哪被绕过？为什么必须在 `save_candidate`/`approve` 内部也过门禁？
   - **解答思路**：原先门禁只加在某一条写入路径或某个路由判断里，`memory_router`、候选批准等路径可以从侧门把未锚定内容写进记忆，属于判断没有唯一归属。现在 `check_memory_write` 放进 store 层的 `save_candidate` 和 `approve` 内部：所有调用最终都要经过这两个入口，候选本身也保存 anchor/evidence_json 溯源列，批准时再次校验，无法通过直接改状态绕过。
5. 召回延迟怎么观测？`memory.recall` 记什么？
   - **解答思路**：召回观测放在 `memory_store.stats` / `last_recall_stats`，并通过 `memory.recall` 事件记录 `latency_ms` 以及召回命中信息，让日志/trace 能看出检索是否慢、用了哪些路；这些只是观测，不参与业务路由判断。可以用 `memory_hybrid_recall_p0`、`memory_temporal_recency_p0` 验证多路融合和近因排序行为，离线也能稳定跑。

**参考要点**
- 纯函数唯一归属 `app/agent_core/memory_retrieval.py`：`tokenize` / `bm25_scores` / `rrf_fuse` / `temporal_rank`；`app/memory/memory_store.py::recall` 编排；FTS5 trigram 索引 `atoms_fts`（仅作可重建索引），缺 FTS5 自动回退 Python BM25。
- RRF 融合各路排名，temporal rank 打破平局并给 stale 降权但不隐藏；embedding 低于阈值不召回（`MEMORY_SEMANTIC_MIN` 默认 0.5）；`MEMORY_EMBEDDING=1` 开启语义路。
- 写入门禁唯一在 store 层：`check_memory_write` 在 `save_candidate` / `approve` 内部调用（覆盖 memory_router 等所有写入路径）；候选表带 anchor/evidence_json 溯源列；未锚定 Fact 被拒，approve 同样过门禁。
- 观测：`stats` / `last_recall_stats` 与 `memory.recall` 事件记录 `latency_ms`；黄金 `memory_hybrid_recall_p0`、`memory_temporal_recency_p0`。

**真实事故与证据**
- 坑 8（记忆写入门禁可被绕过）、坑 12（本地 embedding 缓存丢失导致 3 个 golden 假失败）、坑 30（中文姓名口径）。
- `AGENTS.md` §5 长期记忆行；`tests/test_memory_retrieval_p0.py`、`tests/test_memory_system.py`、`tests/test_self_attribute_memory.py`；黄金 `memory_add_uses_guard`、`memory_write_guard_at_store`、`memory_recall_scores_all`。

**红旗信号**
- 「接个向量库就行」，答不出缺索引回退、时间近因、门禁归属。
- 门禁只在工具/调用方判断，store 层永不拒绝。

---

#### Q16 ｜ 自我修复 Agent：只读日志、模型反思只作审计、动作白名单与水位线怎么配合？

**简历钩子**
> 「日志切片 `mode=ro` + 脱敏、确定性归因、模型反思只进 evidence、`SAFE_ACTIONS` 白名单、`self_repair.sqlite` 水位线。」

**考察点**：给 Agent 更大自主权时的安全设计；模型输出与可执行动作的隔离；幂等/水位线；观测系统自身可靠性。

**60 秒回答模板**
> 自我修复我把看日志和执行动作隔开。log_slice 用只读 URI 读四张表，有界截断并脱敏密钥、手机号、邮箱等，过滤 bus 事件；self_repair 先确定性归因，再只从 SAFE_ACTIONS 选动作，只有写记忆和升级管理员，绝不自动发消息、执行写工具或重启。模型反思只补根因、建议和级别，放 evidence.model_reflection，不能进规则或动作。台账和水位线在独立 sqlite，成功才推进；402 和 429 连可选模型都不调。

**深挖追问**
1. 日志切片只读什么库、怎么建只读连接？缺库/缺 trace 返回什么？有界截断限制哪些维度？
   - **解答思路**：`log_slice` 只读 `agent_logs.sqlite`，用 SQLite URI `mode=ro` 建只读连接，按 trace 汇总 `request_traces`、`journal_events`、`console_logs`、`write_audits`；缺库、缺 trace 或缺表都返回 `None`，调用方据此说明无法切片而不是报错 500。截断是有界的：事件数 `MAX_EVENTS`、控制台行数 `MAX_CONSOLE_LINES`、提示词字符数 `MAX_PROMPT_CHARS`、工具循环数 `MAX_TOOL_LOOPS`、模型调用数 `MAX_MODEL_CALLS`，同时过滤 `bus.*` 镜像事件，避免日志切片本身变成新的隐私或内存问题。
2. 脱敏覆盖什么？怎么避免把 `total_tokens` 这类计数误脱敏？`to_prompt()` 怎么保证有界且 JSON 有效？
   - **解答思路**：`redact_text` 覆盖 API key、令牌、`Bearer`、`sk-*`、手机号、邮箱和证件号等，并返回脱敏计数；它识别键名和值模式，不把 `total_tokens`/`prompt_tokens` 这类计数字段误当密钥。`to_prompt()` 先做有界裁剪和列表收缩再序列化，保证输出是合法 JSON 而不是直接截断字符串导致 JSON 损坏，并且有字符上限，方便安全送给可选模型反思。
3. 归因是确定性的还是模型做的？模型反思能写进哪些字段、绝不能进入哪些字段？
   - **解答思路**：归因主体是确定性函数 `diagnose_slice`：按 402 余额不足、429 限流、链路异常、可选模型失败、工具超时/失败、质检拦截、覆盖缺口、预算耗尽、空答复等规则分类。模型反思只是可选补充，最多填 `root_cause`/`advice`/`severity`，保存在 `evidence.model_reflection` 中仅供审计；它绝不进入记忆写入规则、安全动作选择或用户答复建议，避免模型自己诊断自己、把错误结论写回系统。
4. `SAFE_ACTIONS` 为什么只有写记忆和升级管理员？为什么绝不自动重试/发消息/重启/改代码？
   - **解答思路**：`SAFE_ACTIONS` 只有 `memory_procedure`、`memory_episode` 和 `escalate_admin`：写结构化记忆和升级管理员记录都是低副作用、可审计的补充动作，不会改变外部世界。自动重试工具、发送消息、重启服务或改代码会造成重复发送、级联故障或越权，违反单出口/写确认等不变量；所以系统只沉淀经验并上报，把真正的写操作恢复交给管理员和受控流程。
5. 水位线放哪、部分失败怎么办？重复失败按什么签名计数？402/429 时为什么完全跳过模型？
   - **解答思路**：水位线是 `last_trace_row_id`，存在独立 `self_repair.sqlite` 的 `meta` 表中；处理成功一条 trace 后才推进，遇到失败直接 break 并保留原水位线，下一次继续重试未成功项，既不丢也不重复。重复升级按 `signature`（工具 + 失败类型等具体签名，不是大类）计数，只有同签名近期重复达阈值才升级管理员；402/429 时连可选反思模型都不调用，因为此时调模型既浪费又会继续撞故障接口，直接走确定性分类和台账。

**参考要点**
- `app/agent_core/log_slice.py`：SQLite URI `mode=ro` 读 `request_traces`/`journal_events`/`console_logs`/`write_audits`；按 `MAX_EVENTS`/`MAX_CONSOLE_LINES`/`MAX_PROMPT_CHARS`/`MAX_TOOL_LOOPS`/`MAX_MODEL_CALLS` 有界处理；`redact_text` 脱敏密钥/令牌/Bearer/`sk-*`/手机号/邮箱/证件号并计数，不把 token 计数字段误认密钥；过滤 `bus.*` 镜像事件；`to_prompt()` 有界 JSON；缺库/缺 trace/缺表返回 None。
- `app/agent_core/repair_store.py`：独立 `self_repair.sqlite`（`state_path`），`repairs(trace_id UNIQUE)` + `meta` 水位线 `last_trace_row_id`；只有行成功后推进，失败 break 保留水位线；旧库自动 ALTER 迁移 `signature`。
- `app/agent_core/self_repair.py`：`diagnose_slice` 确定性归因（402/限流/链路异常/可选辅助失败、工具超时/失败、回复质检拦截、覆盖缺口、预算耗尽、空答复等）；`plan_repairs` 只从 `SAFE_ACTIONS={"memory_procedure","memory_episode","escalate_admin"}` 选动作；`_REPAIR_KINDS` 登记表驱动中文名/建议/学习/升级属性（面板标签派生）；同签名近期重复达阈值才升级管理员；工具失败按「工具 + 失败类型」签名拆分。
- 模型反思（`SELF_REPAIR_MODEL_MAX_CALLS` 默认 8）只补 `root_cause/advice/severity` 存入 `evidence.model_reflection`，**不进入记忆规则/动作/答复**；402/429 时不调模型；后台 `self_repair_loop` 由 `reply_bot.app()` supervise 启动，`SELF_REPAIR_ENABLED=0` 可关；CLI `python -m app.agent_core.self_repair run --once [--no-model] [--no-memory]` / `status --limit N`。
- 动作只写分层记忆（`MemoryStore.save_procedure/save_episode`，命名空间 chat_id、`evidence_refs=[trace_id]`）与台账 / `self_repair.completed` 事件；**绝不自动执行写工具、发送消息、改代码或重启服务**。

**真实事故与证据**
- 坑 37（失败回合只留日志，同类问题反复发生无法沉淀）、坑 38（自修复归因/反思失真 + 可选模型失败误报）、坑 31（402 持续撞接口）。
- 黄金：`self_repair_slice_loop`；测试 `tests/test_self_repair.py`、`tests/test_self_repair.py` 新增 7 项；`AGENTS.md` §5 日志切片/自我修复行。

**红旗信号**
- 「让模型看日志然后自动修/自动重发」——越过只读与确认边界。
- 模型反思结果直接写进规则或动作；没有水位线/幂等，重启重放全部历史。

---

### D. 运行时不变量、评测与可观测（Q17–Q21）

---

#### Q17 ｜ 运行时收口：单出口与覆盖必达怎么保证 Agent 不发两条、不漏答？

**简历钩子**
> 「六阶段流水线、单出口 `compose_turn`、`PartialAnswer` 契约、`coverage.resolve_gaps`、AST 守卫。」

**考察点**：Agent 运行时不变量；多诉求与多任务覆盖；架构约束可执行化（而不是只写文档）。

**60 秒回答模板**
> 我把单出口和覆盖必达当工程约束，不靠提示词提醒。主链只取事件、走阶段、发结果，每阶段只返回 Decision，handler 只返回 PartialAnswer，发送唯一出口是 compose_turn。覆盖判定唯一在 coverage 的 resolve_gap_items，render 只消费缺口；子问题合法性放意图契约层，否则编造子问题在覆盖前会变待答任务。AST 守卫禁止单出口外调 send_reply，pipeline 不能导入 reply_bot 或发送，主链 if 数也被锁住。

**深挖追问**
1. 六个阶段各回答什么问题？主链 `_handle_event_impl` 还剩什么？为什么阶段只返回 `Decision`、handler 只返回 `PartialAnswer`？
   - **解答思路**：六阶段分别是：准入判断消息是否处理、安全性如何；意图把问题变成结构化决策；计划生成子问题/工具步骤与证据需求；覆盖检查所有子问题是否被答到；发送统一 polish、notice、send、record；降级在模型链路失败时决定告知方式。主链 `_handle_event_impl` 只负责取事件、依次调用阶段、发送结果，阶段只返回 `Decision` 而不做 IO/发送，这样决策可测试、可回放。handler 只返回 `PartialAnswer(text, source, covered_sub_ids)`，不自己发送、不自己判断覆盖，保证 I1 和 I2 没被下游复制。
2. 如果某个 handler 自己调 `send_reply`，怎么发现？AST 守卫和运行时测试各自覆盖什么？
   - **解答思路**：如果 handler 自己调用 `send_reply`，静态上会被 `tests/test_single_send_exit.py` 扫全仓发现：AST 断言除 `message_delivery` 传输层和 `bot.py` 外不得出现 `send_reply(`，`tests/test_pipeline_phases.py` 还限制主链 if/行数和 pipeline 模块不得导入 `reply_bot` 或发送。运行侧测试用假发送器验证一轮只调用一次、历史只在发送成功后记录、故障说明也不重复发；静态守卫防新代码违规，行为测试防绕过/重复调用，两者互补。
3. 「我们部门的产品经理分别是哪几个，根据他们的姓氏写一首歌」只回名单——覆盖判定唯一在哪？为什么 `render.ensure_answer_complete` 不能自己判定？
   - **解答思路**：覆盖判定唯一归 `app/agent_core/delivery/coverage.py` 的 `resolve_gap_items` / `resolve_gaps` / `gap_count`：它把模型/兜底得到的子问题与 handler 返回的 `covered_sub_ids` 对比，缺口交回管线补答一次。`render.ensure_answer_complete` 只消费 coverage 给出的缺口，不再自己判哪些算缺口或补答是否有效；否则同一判断在 render 和 coverage 两份，会出现「列表型答案被误判漏答」或重复补答。
4. 子问题合法性为什么归意图契约层而不是覆盖层？`invents_filter` / `quotes_only` 各防什么？
   - **解答思路**：子问题合法性必须在意图契约层 `intent_contract.invents_filter/quotes_only` 判断，因为子问题一旦在意图阶段通过，就会在计划前变成一个独立的待答任务，覆盖层再过滤已经太晚，用户会看到凭空的额外条件。`invents_filter` 防子问题凭空多出原文没有的强筛选词（编造条件），`quotes_only` 防只在引用块里出现的诉求被当成本轮任务；意图升级和覆盖缺口共享同一份校验后清单。
5. 什么时候缺口只记日志、什么时候必须对用户明说？多任务 ≥5 个子任务怎么发？
   - **解答思路**：覆盖判定的缺口如果有实质答案、只是可补充的细节不足，记观测日志即可，不打扰用户；没有答案或核心诉求完全没覆盖时必须向用户明说，不能沉默漏答（I2 要求未被覆盖的要显式说明）。多任务发送为了不刷屏也不单条超长：<5 个子任务汇总后一次发完，≥5 个按每 2 个一组分批发送（固定汇总/完成语），所有发送仍走 compose 单出口。

**参考要点**
- 六阶段：准入 → 意图 → 计划 → 覆盖 → 发送 → 降级（`reply_bot._stage_*`；纯裁决在 `app/agent_core/pipeline/`：`admission.py`/`plan.py`/`degrade.py`）；主链只剩「取事件 → 走阶段 → 发结果」（32 行 / 2 if 量级）；每阶段返回 `Decision`，不直接发送。
- 唯一发送出口 `app/agent_core/turn.py::compose_turn`（polish → notice → send → record）；`reply_bot._send_turn_answer`（回合内）与 `_say`（回合外通知、不写历史）只是注入包装；守卫 `tests/test_single_send_exit.py`（AST 断言 `message_delivery`/`bot.py` 之外不出现 `send_reply(`）、`tests/test_pipeline_phases.py`（主链 ≤5 if、pipeline 不得发送/导入 reply_bot）、`tests/test_ownership_guards.py`。
- handler 只返回 `PartialAnswer(text, source, covered_sub_ids)`；`app/agent_core/delivery/coverage.py::resolve_gap_items`/`resolve_gaps`/`gap_count` 是 I2 唯一判定；`render.ensure_answer_complete` 只消费缺口；补答是否有效同样用 `gap_count`。
- 子问题来源：`SUB_SPLIT_RE` 只切「以及/并且/还有/另外/同时/顺便/；」，作用在 `strip_quoted(question)` 上；模型 `sub_questions≥2` 才升级 multi_task；`intent_contract.invents_filter/quotes_only` 在意图层过滤（否则编造子问题会先变成待答任务）。
- 缺口分级：有实质答案的缺口只记可观测日志；没有答案必须明说；澄清合并问题打 `_clarify_merged` 禁快路径；≥5 个子任务按每 2 个一组发送，<5 一次发完；多任务汇总为一条不刷屏；`verify_task_completion` 对 `list` 型偏严注意误判。

**真实事故与证据**
- 坑 2（只答一半）、坑 11（多诉求只答第一问）、坑 25（多任务含天气被压成联网搜索）、坑 5（原文整段泄漏）。
- 黄金：`p1_single_send_exit`、`p1_replay_equivalence`、`turn_compose_single_exit`、`*_history_only_on_send`、`golden_multi_task_split`、`coverage_unified_entry`、`real_list_still_missing`、`coverage_silent_with_answer`、`coverage_notice_without_answer`、`multi_task_subtasks_filled`、`multi_task_single_send`、`multi_task_grouping`、`sub_question_validity_owner`；测试 `tests/test_pipeline_phases.py`、`tests/test_single_send_exit.py`、`tests/test_task_completion.py`。

**红旗信号**
- 觉得「多写几条 prompt 让模型自己别漏」就行；把覆盖判断塞进 render 或 handler。
- 发送散落在多个分支，等价性只靠人工 review。

---

#### Q18 ｜ 评测体系：为什么主 KPI 是答案不是意图标签？真实采集、任务级门禁与合成标注怎么防自欺？

**简历钩子**
> 「答案级五指标、任务级 50 条标注集（14 真事故 + 36 合成标注）、真实 `turn.answered` 采集、判分器 selftest、全指标门禁。」

**考察点**：评测设计能力；是否知道指标会诱导刷分；能否诚实地标注数据来源、暴露局限；确定性判分与 LLM 判分的先后顺序。

**60 秒回答模板**
> 评测上我把答案当主 KPI，意图准确率只做诊断，否则很容易回去加规则刷分。答案级看禁止项、事实命中、覆盖、弃权和通过率；真实答复从 turn.answered 抽取，只做观测，绝不参与业务判断。任务级数据集 50 条，14 条来自真实事故，36 条是显式标注的合成场景；source 必须能解析到真实用例或坑号，禁止自引用。判分器缺记录、坏类型、空集都 fail-closed，每项指标有负例 selftest。合成夹具的 1.0 只证明链路通，我不会说成线上效果。

**深挖追问**
1. 意图分类准确率与答案级/任务级指标差在哪？为什么前者会把人带回「加规则刷分」？
   - **解答思路**：意图分类准确率只说明路由标签是否命中了标注，可能通过加关键词/规则刷高，但答案仍可能答非所问、漏答或编造；答案级/任务级指标直接看最终答复是否包含事实、是否出现禁止项、是否覆盖所有子问题、是否在应该弃权时弃权，以及工具/计划/终态是否正确，更接近用户体验。主 KPI 定为答案，可以防止为了标签提分而写规则补丁。
2. 答案级评测怎么拿到真实答复？`turn.answered` 记录什么？为什么一轮内所有 `send_reply` 都要累计？
   - **解答思路**：真实答复由 `_recording_send_reply` 截获：它把一轮内所有经单出口发送的文本累计进 `TURN_ANSWER`，再由 `turn.answered` 写入日志/可抽取数据；`EVAL_CAPTURE` 默认开启，`=0` 可关闭，字符上限 `EVAL_CAPTURE_CHARS` 默认 4000。之所以累计所有 `send_reply` 而不是只取最后一次，是因为多任务或分组发送会发多条，只取最后一条会丢掉前面的答案；这些采集只是观测，绝不参与业务判断或路由。
3. 答案级用例有哪些字段/指标？为什么先代码判分，不把语义判断交给模型？弃权用例怎么判？
   - **解答思路**：答案级用例字段有 `q/must_facts/must_not/must_cover/expect_abstain/trace/why`，计算禁止项违规率、事实命中率、覆盖达成率、弃权正确率和通过率。判分先用代码做确定性匹配，因为结果可复现、便宜、可审计，不需要把整批评测交给模型；只有代码无法判定的语义部分才考虑 LLM 判分或人工抽检。弃权用例不是“只要不回答就对”，而要看预期：应弃权时必须弃权，不该弃权时正常回答才算对，指标是 `abstain_accuracy`。
4. 任务级 50 条怎么构成？14 条真实 vs 36 条合成如何标注？`source` 为什么禁止自引用？
   - **解答思路**：任务集 `task_cases.json` 共 50 条（5 类 × 10，dev 8 / holdout 2），其中 14 条来自真实事故/回归来源，能解析到 `answer_cases.json` 的 id 或 `PITFALLS.md` 的具体坑号；另外 36 条明确标注 `synthetic:<category>` 为合成场景。`source` 禁止自引用（不能指向自己或虚构来源），否则就会形成自我证明的闭环，事故可追溯性和 holdout 的有效性都失效；`validate_dataset` 会校验来源可解析、形状和 PII。
5. 评分器缺记录/坏字段/空用例集怎么处理？selftest 测什么？基线报告属于哪类数据？
   - **解答思路**：评分器对缺记录、坏类型、空用例集 fail-closed，直接报错/失败而不是默认通过；`selftest` 为每个指标构造负例，证明错误样本确实会被降分或拦截。`gate_report` 用 `thresholds.get` 取阈值、不做舍入掩盖边界，`record_missing`/`telemetry_missing` 也参与门禁。`task_records_synthetic.jsonl` 和 `task_baseline_report.json`（pass_rate 1.0）只是合成参考夹具，用于验证评分链路，不是生产效果；真实答案基线是独立报告，不能混用。

**参考要点**
- 主 KPI 是答案：答案级 `forbidden_rate`（目标 0，>0 拒绝合入）、`fact_hit_rate`（≥0.95）、`coverage_rate`（≥0.95）、`abstain_accuracy`（≥0.90）、`pass_rate`；意图标签准确率只是诊断（`AGENTS.md` §10）。
- 答案级：`evals/answer_cases.json`（22 条）每例含 `q/must_facts/must_not/must_cover/expect_abstain/trace/why`；`evals/answer_eval.py` 先代码判分。真实采集：`_recording_send_reply` 把一轮内所有 `send_reply` 累计进 `TURN_ANSWER`，`turn.answered` 落库（`EVAL_CAPTURE` 默认开启、`EVAL_CAPTURE=0` 关闭；`EVAL_CAPTURE_CHARS` 默认 4000）；**它只是观测，不得参与任何业务判断**；`run_answer_evals.py capture --since` 抽取并用 `match_captured` 按问题匹配最新答复；每起线上事故回填 `answer_cases.json`。
- 任务级：`evals/task_cases.json` 50 条（5 类 × 10，dev8/holdout2），14 条真实事故/回归来源（可解析到 `answer_cases.json` id 或 `PITFALLS.md` 坑号，禁自引用）+ 36 条显式 `synthetic:<category>` 合成；`evals/task_dataset.py::validate_dataset` 校验 source/坑号/形状/元数据计数/PII。
- `evals/task_eval.py`：评 pass/forbidden/evidence/decomposition coverage+precision/plan_valid/tool_arg_success/recovery/terminal/p95_latency/avg_tokens；缺记录/坏类型/空用例集 fail-closed；recovery 由 `tool_calls` 反推失败/恢复一致性；`gate_report` 用 `thresholds.get`、不做舍入、`record_missing/telemetry_missing` 参与门禁；`selftest` 给每个指标配负例；`run_answer_evals.py task-selftest` / `task-score ... --out`（门禁失败退出 2）。
- 口径诚实：`evals/fixtures/task_records_synthetic.jsonl` 是按契约人工构造的**合成参考记录**，`evals/task_baseline_report.json` 是其基线报表（`total 50, pass_rate 1.0` 等），只用于验证评分与门禁链路，**不代表线上效果**；CI 另跑 `evals/prompt_baseline.py --check`、`evals/check_exemplars.py`、`tests/run_verified.py` 与黄金集评测 `evals/run_evals.py`。

**真实事故与证据**
- 坑 24（审计只认一种说法、漏事故原话）→ 任务集强制 source 可溯源；坑 31/32/35/37/40/41/45 等真实来源进入任务集。
- 黄金：`task_eval_selftest`、`task_eval_fixture_gate`、`capture_match`；测试 `tests/test_task_eval.py`、`tests/test_task_dataset.py`、`tests/test_evals_confusion.py`；`evals/fixtures/answers_20261208.jsonl`。

**红旗信号**
- 用合成夹具的 1.0 指标冒充「线上准确率」；或拿意图标签 F1 当项目 KPI。
- 判分器缺记录默认给过；只测「正常回答」不测弃权/禁止项。

---

#### Q19 ｜ 回放器与差分：怎么证明 Prompt/Agent 改动没有引入行为回归？

**简历钩子**
> 「不确定性边界 `seams.py` 录制 → 同 `handle_event` 重放 → diff 逐项比对；audit 查历史 journal。」

**考察点**：LLM 应用的不确定系统如何做可证明的回归；回放器自己的失效边界；「先有零阻断 diff，再改架构」的纪律。

**60 秒回答模板**
> 回放器我用同一份不确定性边界录音做重放。seams 是唯一登记表，录下模型、工具、时间等外部调用；回放时未录音的调用必须上报，不静默连真模型。重放走和生产同一个 handle_event，每回合前重置防抖、FAQ、DWS 和会话状态，再和基线逐项 diff 发送、工具和异常。我们用 34 回合 P1 夹具证明重构行为一致，而且每一步先有零阻断 diff 才继续。回放器自己也曾因时间窗口和异常类型制造假差异，所以测试工具本身也被测试。

**深挖追问**
1. 什么是「不确定性边界」？`replay/seams.py` 为什么是显式登记表？未录音调用会怎样？
   - **解答思路**：不确定性边界指一轮运行中不由代码确定、可能每次不同的外部交互：模型调用、工具/子进程、时间、随机数和身份环境等；`seams.py` 用显式登记表列出这些边界，录制时保存输入输出，重放时从录音提供相同返回。未登记的边界无法被录制，若回放时发生未录音调用必须上报为错误/缺失，不能静默连真实模型或网络，否则测试结果不可复现且可能产生真实副作用。
2. 重放和审计分别回答什么问题？怎么查 I1/I6 违规？
   - **解答思路**：重放录制后的录音走同一个 `handle_event`，回答「同一输入下重构后的行为是否与基线一致」，产出可 diff 的发送、工具调用和异常记录；审计 `audit` 则直接查询历史 `journal_events`，回答「过去实际运行中有没有违反不变量」，例如单回合多次发送（I1）或未确认执行写操作（I6），不需要重新执行回合。
3. 同一份录音跑两遍为什么必须一致？每个回合要重置哪些状态（防抖/FAQ/DWS/会话）？
   - **解答思路**：同一份录音重放两遍必须逐项一致，才能证明变的是代码而不是环境；这要求每回合前把跨回合状态清干净：`_route_question_hits` 防抖、FAQ 缓存、DWS 读缓存、会话状态、trace 暂存等都由 `_reset_runtime_state` 重置。测试里不能手动绕开重置，否则第一遍污染第二遍，重放结果不可信（踩过坑 22）。
4. 回放器自己制造过哪两处假差异？这给「测试工具也要被测试」什么教训？
   - **解答思路**：回放器自己制造过假差异：发送时间窗口边界处理取反、异常被包装成不同异常类型，导致本来一致的行为被报成 diff；还有缓存/防抖状态没重置让第二轮表现不同。教训是回放器和 diff 规则本身也要有黄金用例和回归测试（`replay_harness_contract`），不能把测试工具当成天然正确的裁判，必须先验证工具不制造噪声。
5. 什么情况下 diff 差异是阻断的，什么差异可以忽略（耗时抖动）？
   - **解答思路**：发送文本/条数、工具调用及参数顺序、异常类型与关键决策等对外实质行为任何差异都阻断；允许忽略的只有被明确归类为环境抖动的耗时字段，以及不参与语义的顺序噪声（且需在 diff 规则中显式说明）。P1 重构基线的验收是零阻断 diff，不是“看起来差不多”；因此耗时抖动可以忽略，但称呼、工具失败、缺答、重复发送等都不行。

**参考要点**
- `app/agent_core/replay/`：`seams.py`（不确定性边界唯一登记表）→ `recorder`/`player` → `runner.replay_turn`（与线上同一个 `handle_event`）→ `diff`；`audit` 直接查历史 `journal_events`。不确定调用没录音必须上报（fail-closed，不静默连真模型）。
- 每回合前 `runner._reset_runtime_state` 清 `_route_question_hits` 防抖、FAQ 缓存、DWS 缓存、会话状态等；不要手动绕开。
- `tests/fixtures/replay/p1_turns.jsonl` + `p1_baseline.json`；黄金 `p1_replay_equivalence`（发送/工具/异常逐字一致，diff 零阻断）、`replay_harness_contract`（同一录音重放一致；未录音调用必须上报）；P1 夹具 34 回合与词表清理前逐条一致（仅耗时抖动）。
- 反向教材：坑 22（防抖/缓存未清导致第二次假失败）、坑 24（审计只认「回复“确认”执行」漏事故原话）、坑 26（回放器自己制造假差异：发送窗口取反、异常类型被改写，后加回归测试）。
- 纪律：**P1 每一步都必须先有零阻断 diff**，否则不许动 Turn 抽取；回放器让「重构没改行为」可证明而非被相信。

**真实事故与证据**
- `docs/REPLAY.md`、`docs/PITFALLS.md` 坑 22/24/26；测试 `tests/test_replay.py`、`tests/test_p1_replay_equivalence.py`、`tests/replay_fixtures.py`。

**红旗信号**
- 回放只读日志再跑一遍，不处理模型/工具/时钟/随机性等边界。
- 跑出差异就改基线；不先判断哪边是真回归。

---

#### Q20 ｜ 执行日志面板 v2：怎么把 LLM/Agent 排障做成只读、实时、可对比的工具？

**简历钩子**
> 「深色运维控制台、服务端筛选/分页/汇总/facets、模型调用表、阶段耗时占比、瀑布时间线、跨 trace 对比、自修复中心、SSE。」

**考察点**：LLM 可观测（模型调用/Token/阶段耗时/诊断/取消）；前后端边界；只读安全与零外部资源取舍；运行中状态合成。

**60 秒回答模板**
> 日志面板我定位成只读诊断，不做操作入口。后端查询都以 mode=ro 读 agent_logs.sqlite，保留旧接口，支持服务端筛选、排序、分页和 summary/facets；详情给模型调用列表和阶段耗时占比。进行中的回合还没写 request_traces，就从最近 turn.started 合成 running 条目，结束后切回完整记录。实时用 SSE 推送，断线退回轮询；前端单文件零外部资源，支持 URL 同步、跨 trace 对比和查看自修复台账，但不提供重试或改状态按钮。

**深挖追问**
1. 为什么说它是「只读诊断」？所有接口怎么保证不写库、不发消息？缺库/坏参数时行为是什么？
   - **解答思路**：面板定位是排障而非操作入口，只读就保证看日志不会改变生产状态或重复发消息；后端所有查询用 SQLite `mode=ro` 打开 `agent_logs.sqlite`，没有重试、删除、改状态或触发发送的接口。缺库、表不存在或查询参数非法时返回空集合/默认分页，不抛 500；测试验证 `mode=ro`、自修复只读加载和无发送路径引用，避免“看一眼日志顺手触发动作”。
2. 进行中的 trace 还没写 `request_traces`，面板怎么显示？完成后怎么切回完整详情？
   - **解答思路**：进行中的回合还没写最终 `request_traces` 行，面板从最近的 `turn.started`（未 `turn.completed`、默认 15 分钟内）合成 `running` 条目，状态标为运行中；点进详情走 `_load_running_trace_detail`，实时从 journal 事件、模型调用和工具循环拼出当前进度。当回合结束写出 request_traces/turn.completed 后，刷新会自动切回完整的持久化详情，不会丢掉运行中观察到的过程。
3. SSE 已实时推送，为什么还要轮询兜底？URL 状态/对比基准/展开项与滚动位置怎么保留？
   - **解答思路**：SSE 是主通道（0.6s 轮询增量推 `logs-update`），但代理、休眠或网络切换可能让连接断开，所以断线自动回退 5s 轮询，连接正常时还有 15s 兜底同步，保证状态最终一致。UI 状态用 URL 同步 `trace/tab/view/base`，对比基准放 `localStorage`，刷新/SSE 更新时保留展开项与滚动位置，并用 `AbortController` 丢弃过期请求，避免新 trace 被旧响应覆盖。
4. `/api/logs/compare` 对比哪些东西？`stages` 阶段耗时占比与 `model_calls` 怎么算？
   - **解答思路**：对比接口 `/api/logs/compare` 同一 base 与 candidate 并排返回指标差值、阶段耗时差、工具调用/失败变化和诊断差异，方便验证优化是否真的变快或变稳。`stages` 从 trace 的阶段时间线事件按阶段聚合耗时并计算总耗时占比；`model_calls` 从 `model.called` 事件汇总每次模型调用的用途、模型、耗时、token、重试/失败/可选/取消与错误，运行中详情也走同一套实时拼装。
5. 前端为什么坚持单文件、零外部资源、零构建？测试怎么防止引入 CDN/框架？
   - **解答思路**：单文件、零外部资源、零构建能保证面板在离线或内网直接可用，不依赖 CDN、npm 安装或网络稳定性，也避免外部脚本供应链风险；对只读排障工具来说，可复制、可审计、打开即用比前端框架更重要。`tests/test_log_panel_v2.py` 和 `tests/test_diagram_and_trace_panel.py` 检查页面不含外部脚本/样式引用、关键 API 冒烟和只读标记，防止有人引入打包链或 CDN 后破坏这个约束。

**参考要点**
- 后端 `evals/answer_dashboard.py`：所有查询 `mode=ro` 读 `agent_logs.sqlite`；保留 `_load_log_traces(limit=80, query="")` 兼容签名；`_load_log_page(...)` 服务端筛选（status all/running/error/warn/ok/slow/tool_fail、intent、tool、时间窗 all/15m/1h/24h/7d、关键词）、排序（newest/latency/failures）、分页（limit≤500、offset≥0），返回 `{traces,total,has_more,summary,facets}`；summary 含 success_rate/avg/p95/tool_calls/tool_failures/model_calls/model_failures/tokens_total 等。
- 详情：`model_calls`（序号、用途、模型、耗时、Token、成功/可选/取消、错误、开始时间与偏移）、`stages`（`[{stage,name,ms,percent}]`）、`stats` 增 `total_tokens/model_ms/model_failures`、`diagnosis`、`self_repair`；运行中 trace 由 `_running_trace_items` 从最近 `turn.started`（未写 `request_traces`/未 `turn.completed`，默认 15 分钟 `LOG_PANEL_RUNNING_MAX_AGE_SEC`）构造，详情走 `_load_running_trace_detail` 实时拼装。
- `/api/logs/compare?base=&candidate=` 返回指标/阶段/工具/诊断 deltas；`/api/logs/stream` SSE 0.6s 轮询增量推 `logs-update`，断线回退轮询；`/api/self-repair` 只读自修复台账。
- 前端 `evals/execution_log_panel.html` 单文件零外部资源、无构建链、仅深色主题；命令栏、左侧筛选/加载更多、Tab（概览/工具循环/时间线/原始数据）、对比视图、自修复抽屉；URL 同步 `trace/tab/view/base`，`AbortController` 丢弃过期请求，`localStorage` 保存对比基准，`prefers-reduced-motion` 适配；可选模型失败/被取消调用的诊断降为 warn 并说明「已降级/非模型故障」（与 Q5 同源）。

**真实事故与证据**
- 坑 43（日志面板 20 秒刷新才出现新日志，进行中不可见、交互笨重）、坑 35（可选失败/取消误报）、坑 26（时间线对齐）。
- 设计/计划：`docs/superpowers/specs/2026-12-26-log-panel-v2-design.md`、`docs/superpowers/plans/2026-12-26-log-panel-v2.md`；测试 `tests/test_log_panel_v2.py`（列表筛选排序分页、summary/facets、缺库坏参数、model_calls/stages、运行中详情 v2、compare deltas、路由冒烟、无外部资源标记）、`tests/test_diagram_and_trace_panel.py`。

**红旗信号**
- 面板里放「重试/重发/改状态」按钮；为图表引入 CDN/构建链。
- 把运行中 trace 当「没数据」，等回合结束才显示；模型调用只给一句「失败」。

---

#### Q21 ｜ 工程底座：测试隔离、单实例、回放重置与 DWS 只读缓存怎么守住 AI 应用的确定性外壳？

**简历钩子**
> 「`state_paths` 状态路径唯一归属、测试临时目录、单实例锁、回放状态重置、DWS 只读缓存一致性。」

**考察点**：即使核心是 LLM/Agent，支撑系统也必须可重复、可隔离；能讲清至少几个真实「环境/并发/缓存」事故的根因与修法。

**60 秒回答模板**
> 工程底座我先保证可重复和隔离。所有状态路径统一走 state_paths，测试进程自动落临时目录，避免 python -m pytest 误写生产库；断言默认值时显式清空环境变量，防止 .env 覆盖。单实例靠 OS 文件锁，进程内去重跨不了进程。回放和测试重置会清防抖、FAQ、DWS 和会话缓存。DWS 读缓存只缓存白名单只读命令，失败不缓存，写命令按族失效并用族代数和单飞阻止失效前的在途结果回填。验证时我对照 clean HEAD 区分既有失败和本次回归。

**深挖追问**
1. `python -m pytest` 曾把测试日志写进生产 `agent_logs.sqlite`（坑 21）——为什么会发生？`state_paths` 怎么做到自动隔离？
   - **解答思路**：当时 `state_paths._is_test_process()` 只按入口在 `tests/` 等简单规则判断，而 `python -m pytest` 的 `sys.argv[0]` 指向 `site-packages/pytest/__main__.py`，于是被当成生产进程，模块又各自用 `os.getenv(...) or ROOT / 'xxx.sqlite'` 拼路径，测试就写进了生产库。现在所有 6 个库和 `histories.json` 都走 `state_path()`，并用三重判定（`PYTEST_CURRENT_TEST`、`site-packages+pytest`、`tests` 目录）自动切到临时目录，`AGENT_STATE_DIR` 可手工指定，`TestStateDirIsolation` 守护不再直写生产数据。
2. `.env` 的 `load_dotenv(override=True)` 怎么让禅道用例「单独跑绿、整库跑红」？正确断言默认值的方式是什么？
   - **解答思路**：`reply_bot` 导入时执行 `load_dotenv(override=True)`，会把 `.env` 里的配置覆盖进 `os.environ`。单跑某个用例时可能还没导入 `reply_bot` 或没触发加载，断言看到的是代码默认值；整库顺序运行时其他用例先导入了 `reply_bot`，环境被 `.env` 改掉，针对默认值的断言就失败。所以断言默认值不能依赖进程环境，必须用 `patch.dict('os.environ', {变量: ''})` 显式置空，隔离本机 `.env` 的影响。
3. 两个 `reply_bot` 进程同时监听为什么同一问题回两遍？进程内去重为什么不够？单实例锁放在哪？
   - **解答思路**：两个 `reply_bot` 进程同时监听钉钉事件时，都收到同一条消息、各自做去重并各自发送；进程内去重字典只覆盖当前进程，跨不了进程，于是同一问题回两遍。解法是在 `reply_bot.main()` 启动时用 `single_instance.acquire_instance_lock()` 对 `state_path('reply_bot.lock')` 取 OS 级独占文件锁，第二个进程拿不到锁直接退出；`start.bat` 还会先停旧进程再启动，双保险。
4. 回放为什么要重置 FAQ/防抖/DWS/会话缓存？不重置会怎样？
   - **解答思路**：回放要求同一份录音得到逐项一致的结果，而防抖、FAQ、DWS 读缓存、会话状态都会让第二次执行走缓存或直接拒绝重复问题，表现为「第二次答不出来/拿到旧答案」或假 diff。`replay.runner._reset_runtime_state` 在每回合前清 `_route_question_hits`、FAQ 缓存、`clear_dws_cache()` 和会话状态，测试不能手动绕过；否则对比的是残留状态而不是代码行为。
5. DWS 只读缓存怎么保证写后读不脏、失败不固化、突发并发不重复起 node？族代数解决什么竞态？
   - **解答思路**：DWS 缓存只对白名单内的只读命令按族和 TTL 缓存，失败结果不缓存，避免把异常/空输出固化；写命令发往 `_DWS_WRITE_INVALIDATES` 对应族立即失效，并递增 `_DWS_FAMILY_GEN` 族代数，使写之前已经在途的旧读结果返回时因代数不匹配而丢弃，防止写后又被旧值回填。并发同 key 用 `_DWS_INFLIGHT` 单飞只起一个 CLI 进程，等待者共享结果；`--yes`/`--dry-run`/`stdin_text`、未知命令一律直通不缓存。

**参考要点**
- `app/agent_core/state_paths.py`（`state_dir()`/`state_path()`）统一 6 库与 `histories.json`；测试进程自动落临时目录（三重判定：`PYTEST_CURRENT_TEST`、`site-packages+pytest`、`tests` 目录；`AGENT_STATE_DIR` 可手工覆盖）；禁止任何模块自拼 `os.getenv(...) or ROOT / "xxx.sqlite"`；守卫 `tests/test_runtime_state.py::TestStateDirIsolation`。断言默认值必须 `patch.dict("os.environ", {...: ""})` 显式置空。
- `app/agent_core/single_instance.py::acquire_instance_lock` 对 `state_path("reply_bot.lock")` 取 OS 独占锁，`reply_bot.main()` 是唯一调用点；进程内去重跨不了进程（坑 28）；测试 `tests/test_single_instance.py`。
- 回放重置 `replay.runner._reset_runtime_state` 清 `_route_question_hits`、FAQ 缓存、DWS 缓存、会话状态（坑 22）；不手动绕开。
- `app/integrations/dws_client.py`：只读白名单 `_DWS_READ_COMMANDS`（按命令前缀登记族与 TTL：contact 600s、chat_read 60s、chat_meta 300s、docs/minutes 120–600s、calendar 120s、approval 60–600s、attendance 600s），未知/写命令/`--yes`/`--dry-run`/`stdin_text` 一律直通不缓存（默认 deny）；失败不缓存；写命令 `_DWS_WRITE_INVALIDATES` 立即失效对应族，族代数 `_DWS_FAMILY_GEN` 阻止失效前在途结果回填；并发同 key 单飞 `_DWS_INFLIGHT`；`DWS_CACHE=0` 可关；`clear_dws_cache()` 接入回放重置；黄金 `dws_read_cache`、测试 `tests/test_dws_cache.py`。
- 验证口径：`EMBEDDING_BACKEND=none python3 -X utf8 tests/run_verified.py --kinds unit` 与 pytest 全量；离线/无向量/无真实模型时的 FAIL/NOT_RUN 必须与 clean HEAD 对照，不能当本次回归；截至 `f434747` 为 271 个 unit / 全量 284 用例、pytest 1299 passed + 28 既有失败（数字会随提交变化）。

**真实事故与证据**
- 坑 12（embedding 缓存丢失假失败）、坑 21、坑 22、坑 23、坑 28、坑 36（DWS 重复起 node/同回合数据不一致）。
- 文档/测试：`AGENTS.md` §7、`tests/test_runtime_state.py`、`tests/test_single_instance.py`、`tests/test_dws_cache.py`、`tests/test_replay.py`、`tests/test_prompt_quality.py`。

**红旗信号**
- 为让测试通过用忽略/跳过，而不修状态归属；只在入口用进程内 set 当单实例。
- 缓存放 handler 或 `@lru_cache`，写后不失效、失败结果也缓存。

---

### E. Prompt、语义标签与模型工程（Q22–Q26）

---

#### Q22 ｜ 提示词质量门禁与 hash 基线：改了 prompt 怎么防无意退化，又怎么证明是有意修改？

**简历钩子**
> 「提示词质量门禁 `tests/test_prompt_quality.py`、静态提示词 hash 基线 `evals/prompt_baseline.py`、意图示例覆盖检查 `evals/check_exemplars.py`。」

**考察点**：是否知道 prompt 也是工程资产，需要结构约束、回归门禁和显式变更记录；能否分辨「质量门禁」与「hash 基线」各自防什么。

**60 秒回答模板**
> 我把提示词当代码资产管。结构上用 test_prompt_quality 锁住主 prompt 的 XML 分区、标签配对、至少 3 组结构化示例、否定式上限 40、固定拒答话术和不可信内容策略，规划器也有自己的分区与示例断言。变更用 prompt_baseline 对 14 个静态提示词常量做 hash 比对，有意修改必须显式 --update 并在评审里说明；意图示例由 check_exemplars 检查覆盖和区分说明。这样无意改写会被 CI 拦住，有意调整也留下可审计的差异。

**深挖追问**
1. 主 system prompt 为什么要求 XML 分区？`tests/test_prompt_quality.py` 具体断言了哪些段、示例数量和否定式上限？
   - **解答思路**：XML 分区把角色、上下文、格式、安全、行为、输出、工具、示例、约束分段，模型更容易遵守边界，测试也能按段断言。`tests/test_prompt_quality.py` 要求主 prompt 含 `role/context/format/security/untrusted_content_policy/capabilities/behavior/output_format/tools/examples/constraints`，标签必须配对、至少 3 组结构化示例、否定式不超过 40、固定拒答话术和不可信内容策略必须存在；规划器要求 role/protocol/output_format/rules/tools/examples。
2. `prompt_baseline.py` 采哪些对象、hash 什么、怎么保证采集是确定性的？`--check` 与 `--update` 的使用纪律是什么？
   - **解答思路**：`prompt_baseline.py` 用 AST 静态提取模块级提示词常量（当前 14 项，含 `CORE_PROMPT`、`INTENT_SYSTEM_PROMPT`、`PLANNER_SYSTEM`、`SELF_REPAIR_SYSTEM_PROMPT`、主/群画像/roleplay 等），对规范化文本计算稳定 hash 写入 `evals/prompt_baseline.json`；按常量名排序、不依赖运行时变量，保证采集确定。`--check` 发现任何 hash 变化就失败防无意漂移；有意改动必须评审后显式 `--update` 更新基线并提交差异说明。
3. 什么改动会让提示词基线失败但质量门禁仍通过？两类门禁的职责边界在哪？
   - **解答思路**：例如把某条要求换个措辞、改一个示例或删掉一句解释：只要 XML 分区仍完整、示例数和否定式数量仍达标，质量门禁会通过，但 hash 基线会失败，因为它标记「提示词内容被改了」；反过来结构破坏或否定式超限是质量门禁失败。前者检测是否有改动并强制人工确认，后者检测是否违反结构和风格约束，两者都不是行为正确性的证明。
4. 意图示例为什么要单独检查覆盖？`tests/test_intent_exemplars.py` 要求每个意图至少几条示例、检索要命中什么？
   - **解答思路**：意图示例要保证每个意图都能被示例覆盖且可区分，`tests/test_intent_exemplars.py` 要求每个意图至少 2 条示例，并检查示例检索能命中正确意图（如性格画像问题应召回 `chitchat`）；`check_exemplars.py` 还检查一句话区分说明和覆盖，避免某意图多写几个例子却抢走别的意图样本。示例是模型的分类边界，覆盖不足会让模型只能猜。
5. 提示词质量门禁能不能替代行为回归？为什么还要 `run_verified`、答案评测和回放 diff？
   - **解答思路**：提示词门禁只验证结构和静态文本，不能证明模型真的遵守、路由没漂移或答案质量没退化。行为回归还要跑 `run_verified.py` 的黄金用例、答案级/任务级评测和回放 diff；例如只改 prompt 让模型「不要编造」过不了质量门禁之外的事实核验，必须同时有代码侧证据门禁。两类测试互补，缺一不可。

**参考要点**
- `tests/test_prompt_quality.py`：`MAIN_SECTIONS` 覆盖 `<role>/<context>/<format>/<security>/<untrusted_content_policy>/<capabilities>/<behavior>/<output_format>/<tools>/<examples>/<constraints>`；检查标签平衡、至少 3 组结构化示例、否定式数量 ≤40、固定拒答话术与不可信内容策略；`PLANNER_SECTIONS` 检查规划器的 role/protocol/output_format/rules/tools/examples。
- `evals/prompt_baseline.py`：用 AST 抽取模块级提示词常量（当前基线 14 项，含 `CORE_PROMPT`、`INTENT_SYSTEM_PROMPT`、`PLANNER_SYSTEM`、`SELF_REPAIR_SYSTEM_PROMPT`、主/群画像/roleplay 等），计算稳定 hash 写入 `evals/prompt_baseline.json`；`--check` 有漂移即失败，`--update` 需人工确认后更新；`tests/test_prompt_baseline.py` 验证无漂移、核心提示词已登记、采集确定性以及门禁能检出漂移。
- `evals/check_exemplars.py` 与 `tests/test_intent_exemplars.py`：每个意图至少 2 条示例、示例检索能召回正确意图（如性格画像问题应召回 `chitchat`）。
- 边界：质量门禁只证明结构/措辞约束，hash 基线只证明「改过」；行为是否变好要看黄金用例、答案级/任务级评测与回放 diff（Q18/Q19）。仅改 prompt 而无代码侧兜底，仍然不算完成修复（Q1）。

**真实事故与证据**
- 坑 5/29/33：只靠模型自觉导致的原文照抄、roleplay 编造和无质检；提示词改造的量化（否定式约 63→33、XML 标签 28 个配对）见 `PROJECT_GUIDE.md` §5.1。
- 测试/工具：`tests/test_prompt_quality.py`、`tests/test_prompt_baseline.py`、`tests/test_intent_exemplars.py`、`evals/check_exemplars.py`、`evals/prompt_baseline.json`。

**红旗信号**
- 改完 prompt 不跑门禁、不更新基线，或把 hash 基线当「改了就能证明变好」。
- 不知道结构门禁和漂移基线的区别；说「提示词只能靠人 review」。

---

#### Q23 ｜ 语义标签与示例治理：怎么用示例语义替代关键词正则，又如何避免示例系统自己退化成词表？

**简历钩子**
> 「`semantic_labels.LABEL_SETS` 28 组标签、`classify` 示例相似度、`SemanticPattern` 兼容判别器、embedding 优先与字符 n-gram 回退、`reset_cache`。」

**考察点**：对「规则层拍板语义」遗留问题的替代思路；是否理解示例语义的阈值、回退与兜底默认；能否把示例本身当受治理的数据。

**60 秒回答模板**
> 语义标签我用示例相似度替代关键词正则。semantic_labels 登记 28 组、62 个标签，每组配正反示例；classify 算问题与示例相似度，取最高分并检查分数与下界差，不达标返回 none，绝不硬猜。有向量后端用 embedding，没有就回退字符 n-gram Jaccard，离线稳定。SemanticPattern 保留 search/match，match 限句长、提阈值防长句误命中。示例集中、有缓存锁，新判断走 FAKE_INTELLIGENCE_AUDIT 审查。

**深挖追问**
1. `classify` 怎么打分、`min_score` 和 `min_margin` 共同防什么？阈值不满足时为什么返回默认标签而不是最近邻？
   - **解答思路**：`classify` 对每个标签的示例算分取最高分，同时记录最高分和第二高分（或阈值）的差作为 margin；`min_score` 防止整体相似度过低也硬选最近标签，`min_margin` 防止两个标签分数接近、语义含糊时随便选一个。两者任一不满足就返回默认 `none`，因为「不知道」比强行归类更安全，能把问题交回模型或普通流程，而不是制造错误快判。
2. embedding 后端不可用时怎么回退？字符 n-gram 的 Jaccard 相似度和向量相似度能直接混用吗？
   - **解答思路**：没有 embedding 后端时回退到字符 n-gram 的 Jaccard 相似度，纯 Python、离线可复现；有向量后端时走 embedding 相似度，两者分值分布与尺度不同，不能直接混用或用一个阈值套两种后端，应按当前 backend 各自标定阈值。`reset_cache()` 用于测试/回放清理缓存，避免旧向量污染。
3. `SemanticPattern.search` 与 `match` 有什么区别？为什么 `match` 限制 24 字符、`match_min_score=0.88`，还截断搜索文本到 240 字符？
   - **解答思路**：`search` 适合在较长问题里判断是否含某类语义，会把文本截到 240 字符再 `classify`；`match` 用于「整句就是寒暄/收尾」这类必须短句成立的场景，先剥首尾标点、限制 24 字符以内并把阈值提到 0.88，防止长任务句子里夹一个「谢谢」被误判成纯寒暄而结束会话。
4. 哪些场景适合 `semantic_labels`，哪些必须留给模型槽位或确定性协议？举出仓库里已经迁过去的标签组。
   - **解答思路**：适合用 `semantic_labels` 的是短问法形态、安全门禁和兜底语义分类：如 `implementation_probe`、`product_link_request`、`top_leader_question`、`pipeline_status_question`、`session_closing`、`roleplay`、`casual` 及 `chat_evidence` 兜底。涉及角色/部门/范围/成员子集/内容需求等复杂槽位应交给模型 `slots`，固定命令和表单解析留给确定性协议；仓库已把内容总结/画像正则、产品链接/一把手/构建问法、实现探查、会话收尾等从正则迁到语义示例或模型槽位。
5. 新增一组标签/示例要走什么流程，怎么避免示例慢慢变成「换皮关键词表」？
   - **解答思路**：新增组要先确认判断属于语义门禁还是模型槽位的职责，集中在 `semantic_labels.LABEL_SETS` 登记正反例、阈值和用途，过 `docs/FAKE_INTELLIGENCE_AUDIT.md` 自查，并补 `tests/test_real_intelligence.py` 等回归，确保示例不是把关键词换个形式写进去。复杂语义优先让模型输出结构化 slots，semantic_labels 只保留门禁/兜底，避免越补越多变成换皮词表。

**参考要点**
- `app/agent_core/semantic_labels.py::LABEL_SETS` 当前 28 组、62 个标签（如 `chat_evidence`、`casual`、`implementation_probe`、`product_link_request`、`top_leader_question`、`pipeline_status_question`、`session_closing`、`roleplay` 等）；`classify(question, label_set, min_score=0.50, min_margin=0.01, default="none")` 返回 `LabelResult(label, score, margin, backend)`。
- 打分：有 embedding 后端时为向量相似度；否则为字符 n-gram Jaccard。每个 label 的示例向量按 label 懒计算并加 `_VEC_LOCK` 缓存；`reset_cache()` 供回放/测试清理。
- `SemanticPattern`：`search` 截断 240 字符并调用 `classify`；`match` 先剥首尾标点、限制短句长度（默认最多 24 字符）并提高 `match_min_score`（默认 0.88），用于「纯寒暄」等必须整句成立的场景。
- 治理：示例是与词表同等受控的语义数据，必须集中登记、每组至少正反例；新增前对照 `docs/FAKE_INTELLIGENCE_AUDIT.md`，凡是需要理解角色、范围、计数还是原文需求等复杂语义，应优先交模型 `slots`，示例标签只做门禁/兜底；用 `tests/test_real_intelligence.py` 防止规则冒充语义。

**真实事故与证据**
- 坑 17（词表冒充语义理解）、坑 29（无证据 roleplay）、坑 41（隐私拒绝正则误伤组织架构问题）、坑 45（会话静默结束语义判断）。
- 测试：`tests/test_intent_exemplars.py`、`tests/test_real_intelligence.py`；代码：`app/agent_core/semantic_labels.py`；文档：`docs/FAKE_INTELLIGENCE_AUDIT.md`。

**红旗信号**
- 「把示例写成关键词同义词列表」或者认为示例相似度可以全权代替模型理解。
- 没有阈值/边距/默认值/回退后端概念，也不清理示例缓存。

---

#### Q24 ｜ 静态前缀、token 成本与紧凑 Prompt：怎么省 token 又不丢能力？为什么紧凑方案验收后默认关闭？

**简历钩子**
> 「静态提示词前缀与供应商缓存、`_intent_static_head` 从注册表派生工具目录、`compact_prompt` 99 字符核心 + 契约派生、32 条影子验收后 `COMPACT_INTENT_PROMPT=0` 默认关闭。」

**考察点**：LLM 成本/延迟优化的真实取舍；是否会用实验数据决定上线；理解缓存命中前提与结构化派生对 prompt 维护的价值。

**60 秒回答模板**
> 成本优化我先保静态前缀稳定：静态段从 TOOL_REGISTRY 派生排最前，动态上下文和会话状态放后面，预热与真实请求共享前缀，缓存才能命中。紧凑方案 compact_prompt 把核心压到 99 字符，其余从常量派生。但我在 32 条标注上影子验收时，提示词缩 56%、能力有效率 1.000，但细粒度混淆让路由一致率只有 0.531、准确率降 6.25 个点，所以 COMPACT_INTENT_PROMPT 默认保持 0，不拿省 token 换路由退化。

**深挖追问**
1. 为什么静态段必须在最前、动态段在后？如果每次把当前时间或原文插到前面会破坏什么？预热请求为什么需要和真实请求前缀逐字一致？
   - **解答思路**：供应商前缀缓存只对完全相同的开头生效，静态段（系统约束和工具目录）必须放最前且不变，动态原文/上下文/会话状态放后面才能复用 KV cache。若每次把当前时间、原文或随机示例插到静态段之前，前缀每次都变，缓存全失效；预热请求也必须和真实请求使用逐字相同的静态头（同一管理员只读工具目录），否则预热的缓存前缀匹配不到在线请求。
2. `compact_prompt` 由哪几部分组成？工具目录和输出 schema 分别从哪份数据派生，为什么不写死在提示词里？
   - **解答思路**：`compact_prompt` 由 99 字符核心 `CORE_PROMPT`、从 `TOOL_REGISTRY` 派生的工具目录、从 `CAPABILITIES` 派生的能力索引、从 `OUTPUT_FIELDS` 派生的输出 schema 组成。工具和 schema 不写死在提示词里，是因为工具契约和字段定义会演进，写死会立刻与实际注册表/校验逻辑漂移；从单源派生才能一处修改、全链路一致。
3. `validate_tool_decision` 校验哪些东西？`requires_confirmation` 在这里怎么体现「只挂起不执行」？
   - **解答思路**：`validate_tool_decision` 校验：能力是否已登记、工具是否在 `TOOL_REGISTRY` 且属于该能力白名单、参数是否通过 `ToolRegistry.validate_params` 校验；如果写工具被调用，只返回 `requires_confirmation=True` 的待确认判定，不执行。`capability_from_tool_call` 再从已校验的工具调用和参数反推细粒度能力，保证模型不能靠编造能力或工具越界。
4. 影子验收的数据是什么口径（多少条标注、哪些指标），为什么「能力有效率高」仍然不切？之后 750 次真实调用验收又得到什么结论？
   - **解答思路**：影子验收是 32 条标注集：压缩后提示词长度下降 56%、capability 有效率 1.000，但共享工具集下细粒度能力互相混淆，路由一致率只有 0.531、准确率下降 6.25 个百分点，所以 `COMPACT_INTENT_PROMPT` 默认保持 `0` 不切。之后用 `evals/capability_cutover_eval.py` 跑 750 次真实意图模型调用，capability 有效率 100%、双写期 capability==tag 375/375，但去掉 32 个 tag 枚举会让 5–8% 真实流量路由漂移（chitchat↔general 约 2% 实质退化），且 C5 答复质量未验证，结论仍是保留双写。
5. 成本/延迟怎么观测？如果要重新推进紧凑方案，还需要补齐哪些指标和门槛？
   - **解答思路**：成本和延迟从 `model.called` 的 tokens/耗时、日志面板 `tokens_total`、`model_calls`、`stages` 阶段占比观测。要重新推进紧凑方案，必须先按能力语义改写每条能力描述并减少工具共享混淆，补齐路由一致率、真实样本准确率、答案质量（C5）、延迟与 token 节省等多门槛验收，不能只看「提示词短了、schema 合法率高」。

**参考要点**
- 前缀缓存：`reply_bot._intent_static_head` 从 `TOOL_REGISTRY` 派生完整工具说明与参数元数据（类型/别名/槽位/枚举/说明），不截断；写工具永不进目录，不传 tools 时用管理员只读目录。静态段在前、动态段（原文/上下文/示例/会话状态）在后，预热与真实请求前缀一致（Q2）。`INTENT_WARM_MIN_QUIET` 在活跃回合过多时跳过预热，避免争用在线通道。
- `app/agent_core/compact_prompt.py`：`CORE_PROMPT` 99 字符；`OUTPUT_FIELDS` 是输出 schema 唯一声明处，`build_output_schema` 生成；`build_tool_catalog` 从注册表派生名称/desc/必填/槽位/需确认；`build_capability_index` 从 `CAPABILITIES` 派生；`build_compact_prompt` 拼核心 + tools + capabilities + output。`validate_tool_decision` 唯一校验能力已登记、工具已登记且属于该能力白名单、参数过 `validate_params`、写工具标 `requires_confirmation`；`capability_from_tool_call` 从模型工具调用派生细粒度能力。
- 证据：AGENTS §6 与 `docs/ARCHITECTURE_REVIEW.md` §8 记录影子验收为 32 条标注，C 版能力有效率 1.000、提示词缩 56%，但共享工具集的细粒度能力混淆导致路由一致率 0.531、准确率 -6.25pp → 暂不切；`COMPACT_INTENT_PROMPT` 默认 `"0"`，回退原双写版本，黄金 `intent_prompt_compact` 只验证压缩提示词保留关键规则且稀疏 JSON 可归一化。
- 能力直出切换验收（`evals/capability_cutover_eval.py`）另跑 750 次真实调用：能力有效率 100%、双写期 capability==tag 375/375，但删掉 32 个 tag 枚举会让 5–8% 真实流量路由漂移、chitchat↔general 约 2% 实质退化，且 C5 答复质量未验证 → 保留双写。成本观测：`model.called` 的 token/耗时、日志面板 `model_calls` 和 `tokens_total`。

**真实事故与证据**
- 坑 5/22（历史固定前缀/缓存键导致重复与串缓存）与缓存命中前提相关；成本/质量权衡记录见 `docs/ARCHITECTURE_REVIEW.md` §7/§8、`AGENTS.md` §6「紧凑 prompt 影子实验」。
- 测试/评测：`tests/test_compact_capability.py`、`tests/test_prompt_baseline.py`、`evals/capability_cutover_eval.py`；黄金 `p2_capability_cutover_harness`、`intent_prompt_compact`。

**红旗信号**
- 只看「token 省了 56%」就上线，不看路由一致率和准确率。
- 把工具目录/schema 手写进 prompt；在动态内容前面插东西破坏前缀缓存还不知道。

---

#### Q25 ｜ 多模型分工与故障域：为什么是单一 provider + 模型链，意图/主模型/图片视频/可选调用怎么拆？

**简历钩子**
> 「单一 provider + `LLM_MODELS`/`INTENT_MODELS` 模型链、意图与主模型解耦、思考链开关、图片/视频独立网关、`OPTIONAL_MODEL_PURPOSES` 与 `model.called` 观测。」

**考察点**：对 LLM 依赖拓扑的理解；故障域划分；是否能区分「主链路失败」与「可选辅助能力降级」，并保证切换可追溯。

**60 秒回答模板**
> 模型层我坚持单一 provider 加模型链，不在代码里偷偷降级。create_with_failover 按候选链尝试并写 trace；单模型对 503 短暂重试，模型链直接切下一候选，避免吃光整条链。意图、主回答、思考链解耦，图片和视频也有独立网关。故障域上，只有主链路失败由 pipeline.degrade 告诉用户；tool_choice、rag_rerank、self_repair 可选失败不进主故障计数；model.called 只记模型、耗时、token、错误和取消标记。

**深挖追问**
1. 为什么只有单一 provider？模型链 `chain_for` 从哪里读候选项？如果 `LLM_MODELS` 只配一个会退化成什么行为？
   - **解答思路**：单一 provider 指所有对话模型走同一个 OpenAI 兼容接口抽象，鉴权、重试、超时、观测和计费都在网关一层处理，业务代码不散落多个 SDK/供应商分支；模型链的候选从 `LLM_MODELS` / `INTENT_MODELS` 配置经 `chain_for()` 展开，只有一项时会退化成 `LLM_MODEL` / `INTENT_MODEL` 单模型模式。单模型模式对 503 等短暂故障短期重试同一模型，模型链模式则按序切换下一候选，避免在当前模型上耗光预算。
2. `LLM_ATTEMPT_TIMEOUT`、`INTENT_ATTEMPT_TIMEOUT`、`INTENT_TIMEOUT`、`LLM_RETRY_MAX` 各自作用在哪层？单模型和模型链的重试策略为什么不同？
   - **解答思路**：`LLM_ATTEMPT_TIMEOUT` 是主模型单次 attempt 上限（默认 20s），`INTENT_ATTEMPT_TIMEOUT` 是意图阶段单次 attempt 上限（默认 8s），`INTENT_TIMEOUT` 是整轮意图总预算（默认 15s×候选数），`LLM_RETRY_MAX` 控制重试次数（默认 3）。单模型临时 503 重试可能恢复；模型链已经备好替代模型，再重试同一错误只会把整条链预算耗尽，所以直接切换；所有这些超时都受外层总预算约束，不允许无限叠加。
3. `LLM_THINKING` 与 `INTENT_THINKING` 为什么分开、默认开还是关？思考链走什么请求字段？
   - **解答思路**：意图模型和主回答模型的目标不同：意图分类要低延迟、稳定，主回答要完整表达；`LLM_THINKING` 与 `INTENT_THINKING` 独立开关且默认关闭，避免思考链拖慢意图分类造成超时。开启时思考通过 `extra_body` 的显式字段传递，并有 `gateway_thinking_body` 黄金用例检查请求体，而不是用看不到的供应商私有参数猜。
4. 哪些用途属于 `OPTIONAL_MODEL_PURPOSES`？它们的失败在日志/面板上如何处理，为什么不能触发 `_note_model_error`？
   - **解答思路**：`OPTIONAL_MODEL_PURPOSES` 包含 `tool_choice`、`rag_rerank`、`self_repair` 三类可选辅助调用；失败时不触发 `_note_model_error`，记录 `decision.route_failed` 或走确定性回退（如 RAG 重排失败退回字面排序），日志面板降级为 warn 并说明「已降级/非模型故障」。因为它们失败不影响主链路有可用答案，错报成模型故障会误导用户并错误触发熔断/放慢正常请求。
5. 图片/视频任务模型为什么独立管理？如果对话模型链切换，是否该连带切换？怎么让「这句话是谁答的」可追溯？
   - **解答思路**：图片和视频模型有独立的模态与供应商路由，不能因为对话模型切换就一起切走导致视觉能力失效或参数不兼容；它们各自有网关和配置。可追溯靠 `model.called` 事件记录 `purpose`、`model`、`requested_model`、`failed_models`、`latency_ms`、`tokens` 和 `cancelled`，面板按调用展示实际由哪个模型回答、是否切换过，不靠猜。

**参考要点**
- `app/integrations/model_gateway.py`：单一 provider（OpenAI 兼容），`chain_for()` 展开 `LLM_MODELS` / `INTENT_MODELS` 候选链，单项退化为 `LLM_MODEL` / `INTENT_MODEL`；`create_with_failover()` 顺序尝试并回调 `_notify_failover` 写 trace（黄金 `gateway_single_model`、`gateway_intent_model`、`gateway_model_failover`）。
- 超时/重试：`LLM_ATTEMPT_TIMEOUT` 默认 20s，`INTENT_ATTEMPT_TIMEOUT` 默认 8s，`INTENT_TIMEOUT` 默认 15s×候选数；单模型 503 短暂重试，模型链模式直接切下一候选；`LLM_THINKING` / `INTENT_THINKING` 独立开关，思考链显式走 `extra_body` 且默认关闭（黄金 `gateway_thinking_body`）。
- 故障域：`OPTIONAL_MODEL_PURPOSES = {"tool_choice", "rag_rerank", "self_repair"}`，可选失败不触发 `_note_model_error`，记 `decision.route_failed` 或降级（如 `rag_lite_retrieve` 重排失败回退字面排序）；RAG 重排通过 `purpose_scope("rag_rerank")` 标记用途。主链路失败由 `pipeline/degrade.py` 分类为 402/429/超时/连接并决定话术。
- 观测：`_emit_model_called` 落 `model.called` 事件，payload 含 `purpose/model/requested_model/latency_ms/attempts/ok/chars/failed_models/error_type/error/cancelled` 及 token usage；不写 prompt/答案正文。`cancelled` 区分上层取消与真实模型故障。
- 图片/视频网关不跟随对话模型链切换（`AGENTS.md` §6 模型链说明），避免视觉能力因对话模型切换意外失效。

**真实事故与证据**
- 坑 3（模型超时仍回正常答案）、坑 31（402 余额不足被答成含糊 APIStatusError）、坑 35（可选模型失败被误报成模型故障）。
- 黄金：`model_error_notice`、`golden_model_error_answer`、`gateway_single_model`、`gateway_intent_model`、`gateway_model_failover`、`gateway_thinking_body`；测试：`tests/test_billing_failure.py`。

**红旗信号**
- 在业务分支里各写一套重试/切模型；所有能力都绑一个模型，主模型挂了检索重排也一起挂。
- 把可选辅助失败当主模型故障，或者反过来把模型故障静默吞成正常回答。

---

#### Q26 ｜ 模型输出不可信：受控槽位、fail-closed 解析与「绝不按模型说的越权执行」怎么落地？

**简历钩子**
> 「受控枚举归一 `normalize_session_control` / `normalize_member_kind`、`resolve_capability` 未登记即丢、`invents_filter`/`quotes_only`、`validate_params`、`validate_tool_decision` 与 fail-closed 解析。」

**考察点**：是否把 LLM 当不可信输入源；能否把「模型判断」和「工程许可」分开；受控字段的脏值、缺字段、伪造能力和越权工具调用如何拒绝。

**60 秒回答模板**
> 我把模型输出当不可信输入。能枚举的槽位先归一：session_control 只认 end/silent_end，member_kind 只认 all/human/bot；模型给的能力过 resolve_capability，未登记就丢弃并记冲突。子问题合法性归 intent_contract，凭空加筛选词或只出现在引用块里的子问题都过滤。工具调用要过契约校验，未登记工具、越权工具、非法参数都不执行；写操作只返回需确认，由 pending 状态机挂起。

**深挖追问**
1. 模型给的受控槽位如果出现枚举外脏值，代码在哪归一/丢弃？`normalize_session_control` 和 `normalize_member_kind` 各自规则是什么？
   - **解答思路**：受控槽位的归一放在唯一归属函数里：`normalize_session_control` 只接受 `end`/`silent_end`，其他值返回空；`normalize_member_kind` 只接受 `all`/`human`/`bot` 及白名单别名，否则空串；意图层在归一化结果时会把这些非法值丢弃（如 `session_control` 直接 pop），工具参数则由 `ToolRegistry.validate_params` 按契约类型/枚举处理。脏值不当成合法输入，更不按模型猜测兜底。
2. 模型输出里哪些字段可以信、哪些必须校验？`resolve_capability` 遇到未登记能力或能力/工具冲突怎么处理？
   - **解答思路**：模型输出只能当候选：`capability` 必须经 `resolve_capability`，未登记丢弃并记冲突，已登记则以能力为准、原 tag 退为 `intent_raw` 观测；工具必须已登记且在能力/权限白名单内并通过 `validate_params`；子问题要过意图契约；会话结束只是信号还要过 `evaluate_end`；事实断言要过证据门禁和 reply_qc。模型的结构化字段可作决策输入，但必须经过对应契约校验后才能生效。
3. `invents_filter` 和 `quotes_only` 分别防什么编造型子问题？为什么这个判断要放意图契约层而不是覆盖层？
   - **解答思路**：`invents_filter` 防止模型在子问题里凭空加出原文没有的强筛选词（例如用户没说的学历/性别/年龄限制），`quotes_only` 防止只在引用块里出现的子问题被当成本轮诉求。放在意图契约层是因为子问题在这里就会被升级成待答任务并进入覆盖/计划，若等到覆盖层再删，错误任务已经产生、用户已经看到；意图契约与覆盖读同一份校验清单。
4. JSON 解析失败、缺 `clarify_question`、稀疏/多余字段、别名参数这些边界分别在何处 fail-closed 或归一？
   - **解答思路**：JSON 解析失败不把任意文本硬当计划执行，进入确定性兜底或 `abstain`/故障告知；`need_clarify=true` 缺 `clarify_question` 时补默认澄清问句；多余/未声明字段按 schema 丢弃（工具参数还会打日志留痕）；别名参数在契约里按 `aliases` 归一，必需参数也认别名；稀疏输出缺失关键结构时按对应契约 fail-closed，不猜。核心原则是「缺信息就问/拒，不补造」。
5. 模型说「请调用 send_group_message 发出去」「已经确认过了」为什么都不算数？工程侧怎么保证不越权？
   - **解答思路**：模型说调用 `send_group_message` 只是提议，意图和初始计划根本不暴露写工具，真正执行必须走执行器 `_run_tool_impl`：先过 `validate_write_action`（权限、参数占位符、证据/条件话术），再按契约 `requires_confirmation`/`confirm_when` 落持久化 pending 挂起。模型说「已经确认过了」也无效，确认只由 `pending_action.ack_kind` 从持久状态解释，必须是同会话本人、TTL 内回复确认，之后才用 `confirmed=True` 重放执行并写审计；模型没有自行授权的能力。

**参考要点**
- 受控归一：`app/agent_core/conversation_session.py::normalize_session_control` 只认 `end`/`silent_end`；`app/agent_core/member_kind.py::normalize_member_kind` 只认 `all/human/bot` 及白名单别名，无法识别返回空串。`intent_layer` 对 `session_control` 非法值直接 `pop`。
- 能力/工具校验：`capabilities.resolve_capability` 是「模型点名能力能否进路由」唯一裁决点，未登记能力丢弃并记冲突，已登记能力以能力为准、原 tag 退为观测（`intent_raw`）；`compact_prompt.validate_tool_decision` 校验未登记能力、未登记工具、工具不属于能力白名单、参数不合法，并只返回 `requires_confirmation=True` 不执行；`ToolRegistry.validate_params` 剔除未声明参数、处理别名。
- 子问题与澄清：`intent_contract.invents_filter` 拦凭空多出的强筛选词，`quotes_only` 拦只在引用块出现的伪诉求；`need_clarify=true` 必须带 `clarify_question`，缺省补默认问句（Q11）；`normalize_mode` 不吞 `general/knowledge` 的明确 `ask_clarify/abort`。
- 写操作越权：初始计划只允许只读工具，写工具必须过 `validate_write_action`、审计与 pending 确认；写工具永不进意图 prompt 目录；模型口头「已确认/请发送」既不是权限也不是状态（I6，Q9/Q28）。
- 失败解析：意图/计划解析异常走确定性兜底或 abstain/模型故障告知（`abstain_source_states`、`model_error_notice`），不把坏输出当正常计划执行。

**真实事故与证据**
- 坑 15/16（意图/取证裁决点缺失、名单意图乱塞）、坑 20（澄清挂起被引用/误确认吞掉）、坑 29（roleplay 无证据编造）、坑 40（向量路由直答群机器人子集）、坑 45（会话静默结束需要模型语义与资格裁决分离）。
- 黄金：`sub_question_validity_owner`、`unknown_tool_params_dropped`、`p1_clarify_authority_model`、`p2_capability_direct_output`、`vector_defers_content_questions`；测试：`tests/test_intent_contract.py`、`tests/test_compact_capability.py`、`tests/test_intent_name_coercion.py`、`tests/test_task_spec.py`。

**红旗信号**
- 直接把模型返回的 dict 塞进执行器或路由；认为「模型说确认了/模型选了工具」就代表授权。
- 遇到枚举外值随便回退成默认语义，或解析失败时猜一个动作继续跑。

---
### F. 确定性工作流、权限、状态与预算（Q27–Q31）

---

#### Q27 ｜ 确定性工作流：请假「模板/草稿→确认提交」、禅道「bug→补丁→确认落盘」怎么控状态与副作用？

**简历钩子**
> 「请假模板与草稿 `StateDict("leave_draft")`、单次确认提交、职务代理人参数归一；禅道两步确认「确认修复/确认落盘」、CodeBuddy 隔离 `git worktree --detach` 工作区、失败不挂起落盘。」

**考察点**：高副作用业务流程为什么需要确定性草稿与分阶段确认；状态/参数/确认词/副作用边界能否落到可验证位置；失败时是否诚实不推进。

**60 秒回答模板**
> 这类高副作用流程我不让模型临场记参数。请假先确定性解析，模板、相对日期和补充信息在 leave_flow 归一，草稿落 StateDict('leave_draft')，TTL 900 秒，按群加用户隔离；预览和确认复用草稿，确认后只提交一次。职务代理人专门拦了「主人」这种展示称呼被抄回参数，agent_override 优先。禅道修复拆两段：先确认修复生成补丁，再确认落盘才应用，不用泛确认授权。补丁只在临时 git worktree --detach 生成，结束删除，失败不挂落盘确认。

**深挖追问**
1. 请假消息为什么要先做模板/草稿再确认，而不是让模型直接调 `submit_leave`？草稿键、TTL、清理时机是什么？
   - **解答思路**：请假提交是外部写副作用，模型直接调 `submit_leave` 容易猜错日期、假别、代理人或把补充信息漏掉，而且无法在提交前让用户核对完整表单。因此先走 `leave_flow` 的确定性解析：模板/相对日期/表单行/补充信息生成草稿，草稿存 `StateDict('leave_draft')`，键由 `draft_key(chat_id, sender_id, sender)` 按群+用户隔离，`DRAFT_TTL=900` 秒；读取/扫描时清理过期项，提交、取消或会话结束/`drop_draft` 时显式清除。
2. `_normalize_leave_agent` 踩过什么真实 badcase？为什么 `agent_override` 优先、展示别名「主人」不能回退成申请人、缺失时不能自动用发送人？
   - **解答思路**：真实 badcase 是请假代理人是真实姓名但展示称呼是「主人」，模型抄回「主人」当参数导致通讯录查无此人，甚至可能把申请人自己当成代理人。`_normalize_leave_agent` 因此规定：`agent_override` 显式覆盖优先；「主人」这类展示别名绝不回退成真实姓名；信息缺失时不能自动用发送人冒充，必须澄清或保留待确认，防止写错审批人。
3. 禅道为什么需要「确认修复」和「确认落盘」两次确认？为什么不用宽泛的「确认」，引用块剥离为什么影响确认匹配？
   - **解答思路**：禅道修复分两种不同风险的动作：生成修复补丁和把补丁落盘（并可能涉及提交/推送）。所以要求先明确「确认修复」才生成补丁，再进行第二次「确认落盘」才应用，宽泛的「确认」不足以授权，避免一句确认就跨越两个副作用。匹配确认前必须用 `strip_quoted` 剥掉引用块，因为用户引用机器人消息再回「确认修复」时，行首锚定曾经被引用内容挡住，导致系统反复重问待确认。
4. 补丁生成工作区怎么建、为什么目录名必须唯一、结束怎么清理？生成失败时为什么不能继续问「确认落盘」？
   - **解答思路**：补丁在隔离工作区生成：git 仓库用 `git worktree add --detach` 到唯一命名的临时目录，普通目录用唯一临时根，避免与历史残留目录撞名导致 git 退出 128；生成结束 `finally` 里 `git worktree remove --force` 并清理临时目录，不污染工作树。生成失败直接返回真实错误（`EXEC_FAILED_PREFIX`），不再挂起「确认落盘」，因为根本没有可落盘的补丁，不能假装下一步还能执行。
5. 请假默认值文件放哪、为什么不能写项目根目录？请假/禅道挂起与统一 pending 状态机是什么关系？
   - **解答思路**：默认值文件必须通过 `state_path('leave_defaults.json', 'LEAVE_DEFAULTS_FILE')` 定位，统一走状态路径层，测试进程才会自动落临时目录、生产部署可通过环境变量迁移；写项目根目录会导致测试污染仓库、不同运行目录行为不一致和权限/只读部署失败。挂起关系上，请假草稿/禅道流程目前各自有领域 StateDict 与确认规则，写工具的统一 `pending_action` 状态机负责契约声明的写确认；`AGENTS.md` 仍把这两条旧流程收敛到同一 pending 语义列为待迁移债务，回答时不要把它们说成已经完全统一。

**参考要点**
- 请假：`app/flows/leave_flow.py` 提供 `parse_leave_request`/`parse_leave_supplement`/`build_leave_template`/`parse_leave_form` 等确定性解析；`_DRAFTS = StateDict("leave_draft")`，`DRAFT_TTL=900`，`draft_key(chat_id, sender_id, sender)` 按人隔离；`load_draft` 过期清理，`save_draft` 写草稿并清理旧项，`drop_draft` 收尾；默认值经 `state_path("leave_defaults.json", "LEAVE_DEFAULTS_FILE")`（测试不写生产根目录，黄金 `leave_defaults_state_path`）。
- 参数事故：`tests/test_leave_agent.py` 头部记录 2026-12-08 线上 badcase（工具成功代理人是真实姓名，但外发按称呼替换成「主人」，模型抄回导致通讯录查无此人）；`office_tools._normalize_leave_agent` 规则：`agent_override` 优先；展示别名（如「主人」）不作为真实姓名回退；缺失不拿发送人冒充。黄金 `leave_draft_persisted`、`leave_defaults_state_path`；测试 `tests/test_leave_agent.py`、`tests/test_leave_flow.py`、`tests/test_leave_continuation.py`。
- 禅道：`app/flows/zentao_flow.py` 挂起落 `StateDict("zentao")`，`TTL=900`；`continue_flow` 先用 `strip_quoted` 去引用块（2026-12-21 事故：引用机器人消息后回「确认修复」被行首锚定挡住，反复重问待确认）；取消词统一处理。第一阶段必须匹配 `_FIX_CONFIRM_RE`（「确认修复」或兼容「确认 + 路径」），单纯「确认」不构成授权；生成补丁后才进入 `apply_patch` 待确认，第二阶段只认「确认落盘」。启用 `_apply_enabled()` 时第二次确认后才应用；未启用只回 diff 并明确「未落盘、未提交、未推送」。
- 补丁隔离：`app/tools/codebuddy_tools.py::generate_patch` 只在隔离工作区运行 CLI；git 仓库用唯一目录的 `git worktree add --detach`，结束后 `git worktree remove --force` 并清理临时根目录（固定目录名会撞历史残留，git 直接退出 128）；失败返回 `EXEC_FAILED_PREFIX`，`continue_flow` 直接如实返回，不挂 `apply_patch`；`put_patch_fence` 包裹 diff 防展示混乱。测试 `tests/test_zentao_flow.py`、`tests/test_leave_flow.py`、`tests/test_leave_continuation.py`、`tests/test_leave_submit_result.py`。

**真实事故与证据**
- 2026-12-08 请假代理人「主人」事故（`tests/test_leave_agent.py` 文档头）；2026-12-21 禅道引用块挡住「确认修复」、worktree 创建失败仍问「确认落盘」（`zentao_flow.py` 注释）；写操作无确认状态机的通用教训见坑 14/20/34。
- 黄金：`leave_draft_persisted`、`leave_defaults_state_path`；测试：`tests/test_leave_agent.py`、`tests/test_leave_flow.py`、`tests/test_leave_continuation.py`、`tests/test_zentao_flow.py`。

**红旗信号**
- 让模型直接调提交/落盘工具，失败后靠上下文猜参数重试。
- 用一个宽泛「确认」授权所有步骤；生成失败仍展示「待确认落盘」；补丁直接写原仓库或 worktree 不清理。

---

#### Q28 ｜ 权限与写操作审计：全员只读、管理员写、参数闸门、幂等去重和审计留痕怎么配合？

**简历钩子**
> 「`WRITE_TOOLS`/`OWNER_ONLY_TOOLS`/`PRIVACY_TOOLS`、`is_admin` 只认身份 ID、`validate_write_action`、`audit_write` 只记长度与 sha256、`WRITE_DEDUP_SECONDS=120`、写工具不进意图目录。」

**考察点**：权限是否按可信身份而不是昵称/提示词实现；写操作闸门是否独立于确认状态机；审计是否兼顾可追溯与隐私最小化。

**60 秒回答模板**
> 权限我不靠提示词说仅管理员，而是三层工程约束。身份只认配置的 sender_id，不看昵称；写工具和 OWNER_ONLY_TOOLS 按权限从目录剔除，写工具永不进意图 prompt。写操作统一过 validate_write_action，未解析占位符、条件化话术或缺证据依据直接拒绝并审计；通过后再看是否需确认。相同写指纹在 WRITE_DEDUP_SECONDS 默认 120 秒内重复被忽略；write_audits 对发送类只记长度、内容 sha256 和收件人，不落正文。

**深挖追问**
1. 管理员身份从哪来、为什么不能用昵称/群角色判断？`OWNER_ONLY_TOOLS` 和 `WRITE_TOOLS` 是什么关系，构建能力为什么开放给非管理员但仍是写操作？
   - **解答思路**：管理员身份只来自配置 `ADMIN_IDS`/`OWNER_IDS` 对 `sender_id` 的精确集合判断，`is_admin`/`is_owner` 不看昵称或群头衔，因为昵称可被随意修改、群角色也不由机器人运行时掌控。`OWNER_ONLY_TOOLS` 是只对管理员开放的个人/敏感工具集合，`WRITE_TOOLS` 是所有带外部副作用的写工具集合；构建能力按要求开放给非管理员，但 `trigger_build` 仍在 `WRITE_TOOLS` 里，所以仍走写网关审计、参数校验和幂等去重（`build_public_to_non_admin` 黄金用例）。
2. 写工具为什么不进意图 prompt 的工具目录？模型要发起写操作时怎么走？
   - **解答思路**：写工具不进意图 prompt 的工具目录（`_open_semantics_tools` 统一剔除 `WRITE_TOOLS`，非管理员再剔除 `OWNER_ONLY_TOOLS`），避免模型在理解需求时自行规划或触发写操作；模型要发起写请求时只能走明确的写能力/命令入口并由执行器处理，执行器调用 `_run_tool_impl`，先过 `validate_write_action` 检查，再按契约 `requires_confirmation`/`confirm_when` 挂起，等用户确认后以 `confirmed=True` 重放。初始计划也不允许写工具，由 ReAct+写网关统一收口。
3. `validate_write_action` 拦截哪几类参数（占位符、条件话术、basis 证据记录），拒绝后是否写审计、是否返回给用户原因？
   - **解答思路**：`validate_write_action` 拦截三类：参数字符串里残留未解析占位符（如 `$N`、空值占位）、发送内容像条件/占位话术或没有确定的文本、缺少有效 `basis` 证据记录的条件性操作（`left/right/met` 等不完整或没有证据编号）。拒绝时 `_run_tool_impl` 会 `audit_write` 记录失败原因、写 `write_denied`，并返回给用户明确原因，不执行也不假装已做。
4. 写操作幂等指纹由什么组成、TTL 多久？同一个写请求在挂起确认前会不会写 audit？`confirmed=True` 重放时去重怎么生效？
   - **解答思路**：幂等指纹由 `_write_fingerprint(name, args, ctx)` 把工具名、归一参数和相关上下文拼成 hash，窗口是 `_WRITE_SEEN` 字典配合 `WRITE_DEDUP_SECONDS` 默认 120 秒；同一指纹在窗口内再次出现会被忽略并提示重复请求。挂起确认前动作还没执行，不写成功审计，真实执行/拒绝才写 `write_audits`；用户确认后以 `confirmed=True` 重放时携带的指纹与首次一致，若此前已经执行过，去重仍会拦住第二次执行。
5. `write_audits` 表字段有哪些，为什么 `send_dm`/`send_group_message` 只记长度和哈希，不记消息原文？
   - **解答思路**：`write_audits` 记录 `tool/sender/sender_id/chat_id/ok/reason/payload`；对 `send_dm`/`send_group_message` 这类发送写操作，`payload` 不保存原文，只增加 `content_len`、`content_sha256[:16]`、`recipient`。这样既能审计谁在什么时候向谁发了多长内容、是否重复/被拒绝，又避免把消息正文、隐私和敏感信息二次落库；排查原文问题走只读日志切片/原始消息入口并脱敏，不靠审计库存正文。

**参考要点**
- 权限：`reply_bot.ADMIN_IDS`/`OWNER_IDS` 来自环境变量；`is_admin(sender_id)` 只查 `ADMIN_IDS`，`is_owner` 只查 `OWNER_IDS`，不信任昵称。`OWNER_ONLY_TOOLS` 列个人文件/日程/纪要/发送/审批/记忆等；构建能力已开放给非管理员，但 `trigger_build` 仍属 `WRITE_TOOLS`，照常过写闸门/审计/去重（黄金 `build_public_to_non_admin`）。
- 工具目录：`_open_semantics_tools(is_admin_user)` 是意图 prompt、执行白名单、规划器共用的唯一只读目录：先 `TOOL_REGISTRY - WRITE_TOOLS`，非管理员再减 `OWNER_ONLY_TOOLS`；写工具永不进目录；规划初始计划只允许读工具。
- 写闸门：`tool_evidence.validate_write_action` 检查字符串参数中的未解析占位符、发送内容像条件/占位描述、条件性问题缺少有效 `basis`（需 `left/right/met` 与证据编号）；失败返回 `ok=False` 与给用户的 `message`。`reply_bot._run_tool_impl` 对 `WRITE_TOOLS` 或 `confirm_when` 触发的动作调用它，拒绝也 `audit_write` 并记 `write_denied`；通过后才进入 `pending_action.park`（未执行前不写成功审计，避免误导）。
- 幂等：`_write_fingerprint(name, args, ctx)` + `_WRITE_SEEN` 字典，窗口 `WRITE_DEDUP_SECONDS` 默认 120s；命中返回「相同内容刚刚已发送成功，已忽略重复请求」；指纹与挂起重放一致，确认后仍防重复。
- 审计：`audit_write` 写 `write_audits(tool, sender, sender_id, chat_id, ok, reason, payload)`；不存原文，发送类只加 `content_len`、`content_sha256[:16]`、`recipient`。面板/自修复通过只读切片查看 `write_audits`（Q37）。
- 测试/黄金：`tests/test_pending_action.py`、`tests/test_risk_gate.py`、`tests/test_proactive_relevance.py`（管理员也不是任何路径都能私聊）；黄金 `intent_plan_reject_write`、`route_vector_write_reject`、`pending_write_confirm_flow`、`pending_write_mention_all`、`group_delivery_single_exit`。

**真实事故与证据**
- 坑 14（把「艾特每个人」当空话未触发真正 at）、坑 20/34（写确认与投递边界）；历史「隐藏按钮当权限」「模型自称已确认」的风险见 `AGENTS.md` I6 与 `docs/PITFALLS.md`。
- 文件/测试：`app/tools/tool_evidence.py::validate_write_action`、`app/runtime/reply_bot.py::audit_write`/`_open_semantics_tools`、`app/agent_core/pending_action.py`、`tests/test_pending_action.py`、`tests/test_risk_gate.py`。

**红旗信号**
- 用 prompt 或昵称判断管理员；认为把按钮藏起来就是权限控制。
- 审计把私聊/群发正文原样落库；写操作失败不记录；只靠 `pending` 不做工具层参数闸门。

---

#### Q29 ｜ 预算与并发：超时、重试、子任务预算、并发上限怎么分层，预算耗尽时怎么不假答？

**简历钩子**
> 「模型 attempt/总超时与 `INTENT_RETRY_BUDGET`、`INTENT_TIMEOUT`、`DECISION_TIMEOUT`、`MULTI_TASK_SUBTASK_BUDGET_SECONDS=150`、部门树 8 路并发 + 35s 墙钟、同轮超时复用。」

**考察点**：LLM/Agent 延迟治理是否分层；重试/并发边界；对「P4 分阶段预算尚未全部完成」是否诚实；失败耗尽时是否明确告知。

**60 秒回答模板**
> 预算我按调用层级分开设。模型层每次 attempt 有独立超时，意图首轮超时会在总预算内裁剪动态上下文短预算重试一次；单模型 503 短暂重试，模型链直接切下一个。执行层给多任务子任务总预算 150 秒，部门树用 8 路并发信号量加 35 秒墙钟和节点预算，超时返回确实取到的部分并标 truncated/note；同轮模型对同一工具同一参数再次调用，直接复用本轮超时结论跳过，不写全局缓存。预算耗尽时逐条列出失败工具和原因建议，不把超时说成没有数据。

**深挖追问**
1. 一次慢模型/慢工具怎么避免拖掉整轮对话？现在哪些层有硬预算，哪些还只是方向（P4 未完成部分）？
   - **解答思路**：目前硬预算主要在模型层（LLM/意图单次 attempt 超时、意图总预算和重试预算、502/503 重试控制）以及执行层（多任务子任务总预算 150s、部门树 35s 墙钟+节点预算、单工具超时、决策可选模型 5s、计划按剩余预算分摊到步骤）。尚未完成的是 P4 的完整分阶段预算（准入/意图/规划/执行/发送各阶段硬截止，超时统一进 compose 并标注）和所有故障策略全收口到单点；回答时要承认这是部分落地，不能说已有全局 compel 硬超时。
2. 意图重试为什么最多两次、且第二次要裁剪上下文？`attempt_budget` 怎么算？`INTENT_TIMEOUT` 和单次 attempt 超时什么关系？
   - **解答思路**：`INTENT_RETRY_BUDGET` 默认 2，最多允许首轮超时后再试一次，避免意图阶段因重试把延迟成倍拉长；第一次超时后把动态近况/示例裁掉，只保留动作、约束、输入和会话状态，降低 token 和延迟，通常能恢复而不是继续超时。`attempt_budget` 按剩余总预算和剩余尝试数分摊（至少 2 秒），同时单次 attempt 仍受 `INTENT_ATTEMPT_TIMEOUT`（8s）约束；`INTENT_TIMEOUT` 是整轮总预算（默认 15s×候选数），重试不能突破总预算。
3. 部门树查询为什么需要信号量 + 墙钟预算 + 节点预算三层？截断时返回什么、如何标注，为什么不能直接报错空结果？
   - **解答思路**：三层解决不同问题：信号量 8 限制同时向 DWS/node 发起的请求数，避免线程/进程风暴；35 秒墙钟确保整个部门树查询早于外部 90 秒工具超时返回，有时间进入答复；节点预算在扩展前限制部门/成员节点总数，防止超大树遍历爆量。超时/截断时返回已经真实取得的部分并标 `truncated`/`note`（说明哪部分未覆盖），不能直接报错返回空结果，否则用户会误以为组织架构为空或没有部门，违反事实与覆盖要求。
4. 工具同轮同参数超时复用为什么只放本轮 `TRACE_DATA`，不放全局缓存？换参数/换回合为什么照常执行？
   - **解答思路**：这个复用只放在本轮 `TRACE_DATA['_timeout_calls']`，因为它是针对「模型在同一轮内反复重试同一超时调用」的防呆，避免把剩余预算浪费在已确定会超时的等待上；不能做全局缓存，因为一次超时可能是瞬时网络/限流/服务抖动，固化成全局缓存会让本可恢复的工具长时间不可用。换参数或换回合会重新尝试，日志记 `tool.reused_timeout`。
5. 预算耗尽时 `run_plan` 和 ReAct 的 observation/答复长什么样？日志和面板怎么看到 `budget_limited`/`timeout_s`？
   - **解答思路**：预算耗尽时 `_run_plan` 不会静默 break：未执行的步骤作为 skipped/failure 写入 observations，并列出失败工具、原因和建议；ReAct 最终答复也会明确说明哪些工具超时/失败以及可以怎么做，不用一句「处理时间已用完」掩盖未答内容，不把超时当成没有数据。日志/面板能看到 journal 里的 `args/failure_kind/error/suggestion/budget_limited/timeout_s/result_preview`，并通过工具循环/诊断展示失败原因和建议。

**参考要点**
- 模型层：`LLM_ATTEMPT_TIMEOUT` 默认 20s、`INTENT_ATTEMPT_TIMEOUT` 默认 8s、`INTENT_TIMEOUT` 默认 15s×候选数（Q5/Q25）；`INTENT_RETRY_BUDGET` 默认 2（限定 1–2），首轮 `TimeoutError/CancelledError` 时用 `slim_user_text`（去掉动态近况/示例，只留动作/约束/输入/会话状态）和 `attempt_budget=max(2.0, budget/(剩余尝试数))` 再试一次；日志标记「首轮预算超时，裁剪上下文短预算重试」。
- 计划/执行层：`DECISION_TIMEOUT` 3.0→5.0s（可选 `tool_choice` 决策）；`MULTI_TASK_SUBTASK_BUDGET_SECONDS=150`；`_run_plan` 每步预算 `min(总预算, remaining/(剩余步骤数))`，剩余预算耗尽时把未执行步骤写入 observations 并输出失败工具与建议，不静默 break；`plan_parallel_waves` 按依赖并行。
- 部门树：`directory_tools.build_dept_tree` 三路并发 + `asyncio.Semaphore(8)` + `DEPT_TREE_BUDGET_SECONDS=35.0` 墙钟预算 + 节点预算先行；超时/截断返回真实已取部分并标 `truncated/note`（避免撞 90 秒外部工具超时，坑 35）。
- 同轮超时复用：`reply_bot._run_tool_impl` 在 `TRACE_DATA["_timeout_calls"]` 记本轮超时结论，模型同参数重试直接返回「跳过重复等待」并记 `tool.reused_timeout`；不写全局缓存，换参数/换回合照常。
- 诚实边界：故障分类与话术已收敛到 `app/agent_core/pipeline/degrade.py`；AGENTS §6 的 P4「分阶段预算 + 故障策略集中到单点」仍列在未完成阶段，不要宣称已有完整 compose 硬预算。观测字段：`model.called` latency、journal 中 `args/failure_kind/error/suggestion/budget_limited/timeout_s/result_preview`，日志面板 `stages`/`model_calls`。

**真实事故与证据**
- 坑 32（多步子任务耗尽后只回一句「处理时间已用完」，部门多候选不统计不画图）、坑 35（全公司架构图 90s 超时 + 可选模型失败误报）、坑 3（超时却给正常答案）。
- 黄金：`diagram_dept_panel_loop`、`plan_repair_multi`、`plan_failure_isolation`、`model_error_notice`、`golden_model_error_answer`、`p2_capability_cutover_harness`；测试：`tests/test_billing_failure.py`、`tests/test_diagram_and_trace_panel.py`。

**红旗信号**
- 没有单次 attempt 超时，失败后无限重试；整个回合只有一个总超时。
- 超时/截断说成「查不到/没有数据」；把总线调用结果缓存到全局影响其他回合。

---

#### Q30 ｜ StateDict：跨轮状态为什么统一落 SQLite + TTL，键与并发读改写怎么设计？

**简历钩子**
> 「`app/agent_core/turn_state.py::StateDict`：SQLite WAL、`kind` 隔离、TTL 默认 900s、`locked()` 复合锁、`MutableMapping` 接口，承接请假草稿、禅道挂起、写操作待确认、会话与澄清挂起。」

**考察点**：是否理解进程内 dict 在重启/多 worker 下的失效；持久化状态的隔离、过期、兼容与并发；能否说清「状态键」如何防串用户/串群。

**60 秒回答模板**
> 跨轮状态我一律走 StateDict，因为进程内 dict 重启就丢、多 worker 不共享，会影响写确认、请假草稿和会话。它用 state_path 落 turn_state.sqlite 并开 WAL；表按 kind 加 key 做主键隔离，值 JSON 序列化，过期时间一起存，读写时自动清过期。每实例用可重入锁保护连接和写入，复合读改写可进 locked()；实现 MutableMapping，旧代码取值、pop、clear 不用改。业务键按群加用户或 asker 设计，避免串人。

**深挖追问**
1. 为什么不能把待确认、草稿、会话放模块级 dict 或 JSON 文件？重启、多进程、多 worker 分别会出什么问题？
   - **解答思路**：模块级 dict 在进程重启即丢，多进程/多 worker 各自一份，写确认会凭空消失或两边都执行；普通 JSON 文件没有事务、并发锁和过期索引，多 worker 同时读写会出现覆盖丢失/半写坏文件，也无法可靠共享 TTL 状态。而 SQLite WAL 支持事务、同机多进程访问和持久化，TTL 可以由 `expires` 字段结合读写时检查统一管理，所以待确认、草稿、会话等跨轮状态都走 StateDict。
2. `StateDict` 的表结构、主键、索引、过期清理在哪做？WAL 开启失败时怎么容错？
   - **解答思路**：表结构是 `turn_state(kind TEXT, key TEXT, value TEXT, expires REAL, PRIMARY KEY(kind, key))`，并对 `expires` 建索引；`value` 用 JSON 序列化。初始化时尝试 `PRAGMA journal_mode=WAL`，失败也不阻断基本使用；写入用 `INSERT ... ON CONFLICT DO UPDATE`，每次连接事务自动提交/回滚；读取与扫描时检查 `expires` 并删除过期行。过期项惰性清理加上业务显式删除，保证不把旧草稿/旧确认当有效状态。
3. `kind` 隔离解决什么？为什么同一个 key 在不同 `kind` 下互不影响？业务键怎么设计才不串群/串人？
   - **解答思路**：`kind` 是业务命名空间隔离：`pending_write`、`leave_draft`、`conversation_session`、`zentao` 等共用一张表但主键前缀不同，同一个 key 不会跨业务覆盖。业务键要能唯一定位群/用户/提问者，例如请假 `chat_id|sender_id|sender`，澄清挂起 `chat_id\0asker`，会话 `chat_id|sender`；这样不同群、不同用户、不同 asker 之间互不串状态，也方便按 kind 做清理与审计。
4. `locked()` 和 `MutableMapping` 接口分别为什么保留？复合读改写如果不加锁会怎样？
   - **解答思路**：`locked()` 给同一 StateDict 实例提供可重入互斥锁，保护「读取旧值 → 判断 → 写入新值」这类复合操作，例如读取挂起确认再删除并执行、检查草稿再更新字段；不加锁时两个并发请求可能同时读到同一状态，一个删完另一个又写回，或双双重放写操作。`MutableMapping` 保留旧代码的 `d[k]`、`get`、`pop`、`clear` 用法，减少迁移风险，同时新代码可用 `locked()` 做原子块。
5. 状态过期/被清理后，各业务如何表现（签请假草稿过期、会话超时、确认超时），有没有清理入口？
   - **解答思路**：过期后由读写/扫描惰性删除（读取抛 `KeyError`）：请假草稿过期后视为没有草稿，需要重新发起/澄清；会话超时由 `get_active` 统一结束并写 `session.ended(end=timeout)`，之后必须重新 @ 开启新会话；写确认过期后 `pending_action` 查不到挂起项，用户说确认时如实回答没有待确认操作，不会误执行。业务清理入口包括草稿提交/取消 `drop_draft`、会话结束清本人挂起 `clear_for` 与 `clear_all`、回放/测试在隔离临时库或 `_reset_runtime_state` 重置，避免手工误删生产状态。

**参考要点**
- `app/agent_core/turn_state.py::StateDict(kind)`：默认路径 `os.getenv("TURN_STATE_DB")` 或 `state_path("turn_state.sqlite", "TURN_STATE_DB")`；`DEFAULT_TTL=900`；建表 `turn_state(kind, key, value, expires, PRIMARY KEY(kind,key))` 与 `expires` 索引；`_init_db` 尝试 `PRAGMA journal_mode=WAL`（失败不阻断）；每次连接自动提交/回滚。
- 行为：`set` 用 `ON CONFLICT ... DO UPDATE`；`_rows`/`__getitem__` 检查或删除过期项（过期读抛 `KeyError`）；`__delitem__` 精准删除；`locked()` 用实例 `RLock` 包住复合操作；实现 `MutableMapping` 让旧调用 `d[k]/get/pop/clear` 兼容。
- 业务键：`leave_flow.draft_key(chat_id, sender_id, sender)` 为 `chat_id|who`；澄清挂起按 `chat_id\0asker` 隔离（Q11）；写操作挂起/确认走 `pending_action`，清挂起可 `clear_for`；会话按 `chat_id|sender`；禅道 `StateDict("zentao")` TTL 900s。
- 测试/黄金：黄金 `turn_state_store`（跨实例 sqlite 共享且可清理）、`leave_draft_persisted`；`tests/test_pending_action.py`、`tests/test_leave_flow.py`、`tests/test_clarify_continuity.py`；只读诊断/回放状态重置见 Q21/Q37。

**真实事故与证据**
- 坑 20（私聊确认贴出 Jenkins 日志：跨入口确认/引用上下文没有正确状态衔接）；坑 45（会话状态多轮持久化与按 asker 隔离）；通用教训见 `AGENTS.md` §3.1 第 8 条「禁止在进程内 dict 里存 pending」。
- 文件：`app/agent_core/turn_state.py`、`app/flows/leave_flow.py`、`app/flows/zentao_flow.py`、`app/agent_core/pending_action.py`、`app/agent_core/conversation_session.py`。

**红旗信号**
- 用模块级 dict/一个全局 JSON 存所有状态；key 不带群或人；没有 TTL；过期只在写入时清。
- 遇到并发丢更新就加更多 sleep 或分散锁，不提供统一的 `locked()` 边界。

---

#### Q31 ｜ 入站网关与主动接话：免 @、机器人过滤、引用处理和主动触发怎么在唯一入口裁决且 fail-closed？

**简历钩子**
> 「`InboundGateway.fast_path_ok` 判定顺序、`is_bot_evt` 群成员 bots 分桶、`accepts_bare_reply`、固定命令/活跃会话免 @、`_check_relevance_and_trigger` fail-closed + 节流 + 结构化 relevance。」

**考察点**：多入口群聊里「谁有资格触发机器人」的边界；网关是否只有一处裁决；主动能力在有风险时是否宁可不答；机器人识别是否基于结构而非昵称巧合。

**60 秒回答模板**
> 入站网关我只留一个裁决点 fast_path_ok：先 mark_seen 去重，再过滤机器人和跳过名单，再调 is_bot_evt 过滤机器人消息，然后放行刚被问确认的本人回复，最后才从当前正文提取 @ 问题。没有 @ 时依次看固定命令、是否只 @ 别人、活跃会话追问，最后回退旧代聊；引用块里的 @ 不算触发。机器人识别靠群成员 bots 分桶加稳定 ID，不靠昵称子串。主动接话默认 fail-closed，失败或无关都静默并节流。

**深挖追问**
1. `fast_path_ok` 的完整判定顺序是什么？为什么 `mark_seen` 必须在最前，`is_bot_evt` 必须在 `accepts_reply`/免 @ 之前？
   - **解答思路**：`fast_path_ok` 顺序是：先 `mark_seen(event_id)` 去重，再按发送人 robot_name/skip_senders 过滤，再 `is_bot_evt` 直接拒，再 `accepts_reply` 放行本人待确认应答，最后才从当前消息正文 `extract_question`；无 @ 时依次判断固定命令、`mentions_others_only` 排除、活跃会话 `session_followup`（只查不续期）、旧 `proxy_chat` 回退，明确 @ 时才 `session_activate`。`mark_seen` 放最前保证同一条事件不会被处理两次或重复激活会话；`is_bot_evt` 在确认/免 @ 前，防止其他机器人的消息被当成真人确认或追问触发写操作/刷屏。
2. 无 @ 分支里固定命令、只 @ 别人、活跃会话追问、`proxy_chat` 回退的优先级为什么这样排？`extract_question` 为什么只看当前消息正文而不看引用？
   - **解答思路**：优先级按「确定性和安全边界优先」排：固定命令是整句纯命令，意图最明确，必须压过会话追问和澄清补充；只 @ 别人（`mentions_others_only`）明确不是对本机器人说的，要排除；活跃会话追问需要已有会话资格，所以排在固定命令之后；`proxy_chat` 是旧兼容兜底，语义最不确定，放最后。`extract_question` 只看当前消息正文，因为引用内容是别人之前说的话，可能含 @ 机器人或另一个请求，若参与触发会把引用误当本轮提问；引用原文只在确定处理后用 `quoted_question` 作为上下文前置。
3. 机器人消息怎么识别？为什么不匹配昵称子串，群成员 bots 分桶的数据从哪来、缓存多久、预热起什么作用？
   - **解答思路**：机器人识别不靠昵称子串，而由网关注入 `is_bot_evt`：基于群成员 bots 分桶（昵称 + 稳定用户 ID），约 10 分钟缓存、启动预热、事件自带 bot 元数据标志，配置名单只作兜底。昵称可重名或出现在长文里，曾出现群昵称「小灵通」碰巧命中配置、评测长文里「@智能小助手2 你来回答」被当真正点名整篇处理的事故；昵称+稳定 ID+分桶能区分真人/机器人，减少误判与漏判，预热则降低冷启动时查成员的开销和延迟。网关缓存绑定群或成员变化时会重建，FIFO 状态也会裁剪。
4. 主动接话为什么必须 fail-closed、怎么做节流去重和上下文注入？`relevance.judge` 返回什么信号，坏输出怎么兜底？
   - **解答思路**：主动接话没有用户明确请求，误发会骚扰群或造成刷屏，所以必须 fail-closed：只有 `relevance.judge` 明确给出相关信号才触发，模型超时、异常、坏输出、无法解析或低相关都静默不回复。去重靠入站 `mark_seen` 与 `_relevance_checked_at` 按群节流，避免同群反复调模型；上下文注入活跃会话 `render_context` 和最近消息，让判断基于当前话题。`relevance.judge` 返回结构化 relevance/signal，坏输出 fail-closed，`signal` 缺失回退 neutral，提示词不含正则提示。
5. 主动触发写什么观测/证据？管理员是否也不允许主动私聊？主动会话记录为什么发送失败不记入轮次？
   - **解答思路**：主动触发通过 `emit_trigger` 写日志/证据，带 `message[:200]`、`relevance`、`signal`、`session` 等字段供回放和排查；主动路径即使管理员也拒绝私聊，避免用主动能力绕过私聊权限。主动接话默认关闭（`proactive_chat_default_off`），且只有真正发送成功后才把本轮记入 bot 历史（`proactive_history_only_on_send`）；发送失败不记轮次，否则历史会让模型以为说过、污染后续上下文和覆盖判断。

**参考要点**
- `app/agent_core/gateway/inbound.py::InboundGateway.fast_path_ok`：① `mark_seen(event_id)` 去重；② 发送人含 robot_name/skip_senders 跳过；③ `is_bot_evt` 命中直接拒；④ `accepts_reply` 命中直接放行并带引用问题；⑤ `extract_question(content)` 为 `None`（本条正文没有 @ 机器人）时：固定命令（`fixed_group_command`，纯句才命中）→ `mentions_others_only` 排除 → `session_followup`（只查不续期，标 `_session_trigger="followup"`）→ `proxy_chat` 回退（清机器人名、内容非空、有中英文数字、排除 skip sender 和红包）；⑥ 明确 @ 时调 `session_activate`、标 `_session_trigger="mention"` 并继续。引用原文不参与触发判断，确定处理后由 `quoted_question` 前置。
- 机器人过滤：`is_bot_evt` 由网关注入，按群成员 bots 分桶（昵称 + 稳定 ID，约 10 分钟缓存、启动预热、事件保鲜），元数据 bot 标志，配置名单只做兜底；事故 2026-12-17（t884a4c84，biu++ 群昵称「小灵通」碰巧命中测试昵称，评测长文里的「@智能小助手2 你来回答」被当真正点名整篇处理）。黄金 `gateway_bot_sender_filter`。
- 主动接话：`reply_bot._check_relevance_and_trigger` 判断失败/无关静默（fail-closed）；`mentions_others_only` 直接跳过；`_relevance_checked_at` 按群节流（日志去重避免重复模型调用）；注入会话 `render_context` + 最近上下文；调用 `relevance.judge` 解析结构化 relevance/signal（`tests/test_relevance.py` 覆盖坏输出 fail-closed、`signal` 缺失回退 neutral、prompt 不含正则提示）；成功 `session.record_turn` 并 `emit_trigger` 带 `message[:200]/relevance/signal/session` 证据；主动路径即使管理员也拒绝私聊（`test_proactive_relevance.py::test_proactive_path_denies_dm_even_for_admin`）；发送失败不写 bot 历史（黄金 `proactive_history_only_on_send`）；主动接话默认关（`proactive_chat_default_off`）。
- 测试：`tests/test_proactive_relevance.py`（证据、管理员私聊拒绝、强制回复跳过、去重、真实 sender_id）、`tests/test_runtime_state.py`（网关缓存复用/绑定群变化重建、FIFO 状态裁剪）；黄金 `gateway_bot_sender_filter`。

**真实事故与证据**
- 坑 42/45（活跃会话与静默结束被闲聊带跑）；2026-12-17 t884a4c84 机器人长文误触发（`AGENTS.md` §6）；坑 14（只 @ 别人/引用信息误触发边界）。
- 代码：`app/agent_core/gateway/inbound.py`、`app/runtime/reply_bot.py::_check_relevance_and_trigger`、`app/agent_core/relevance.py`；测试：`tests/test_proactive_relevance.py`、`tests/test_relevance.py`、`tests/test_runtime_state.py`。

**红旗信号**
- 在网关里加「最近 N 分钟说过话免 @」「内容含机器人名就接」这类 if；在多个入口各判一次机器人/引用。
- 主动接话失败默认继续问/追问；用昵称字符串判断谁是机器人；引用块里的 @ 也当触发。

---
### G. 消息可靠性、主动能力、检索与外部素材（Q32–Q36）

---

#### Q32 ｜ 消息可靠性与幂等：重复事件、重复发送、崩溃后的 pending 怎么收敛而不误拦合法重复？

**简历钩子**
> 「`mark_message_seen` 有界去重、`chat_messages` 按 `message_id` 幂等、`Outbox` 状态机 pending/sent/unknown/confirmed/failed + `RECOVERY_SECONDS=300` + `reconcile`、`make_key` 带 request_id/时间窗。」

**考察点**：分布式/多进程现实下的「至多一次 vs 至少一次」取舍；幂等键设计；崩溃恢复；为什么不能只靠内存 set 或永久业务键。

**60 秒回答模板**
> 消息可靠性我分三段。入站用 mark_message_seen 有界去重；它只是进程内第一道，跨进程和补投靠 chat_messages 按 message_id 幂等写入，重复只留首条和原始时间。出站用 Outbox 状态机：先 claim 占位，成功、未知、失败分别落状态；崩溃遗留的 pending/failed 超 300 秒可重新占位，sent/unknown 交给 reconcile 对账，未知保持未知不猜。make_key 加 request_id 或时间桶防误拦合法重试。

**深挖追问**
1. `mark_message_seen` 用什么数据结构、上界多少、过期怎么清？它为什么不能承担跨进程幂等？
   - **解答思路**：`mark_message_seen` 用有界 `OrderedDict[str,float]`，最多保留约 512 个 message_id，按写入时间清理过期项并淘汰最旧；它只是进程内第一道去重，内存表不跨进程共享，重启即空，所以多 worker/多实例或补投仍可能重复处理，必须靠 `chat_messages` 按 message_id 持久幂等、Outbox 持久幂等和单实例锁兜底。
2. `chat_messages` 的 `message_id` 幂等写入怎么做？补投消息为什么要保留原始发送时间，而不是落库时间？
   - **解答思路**：`append_chat_message`/`_write_chat_message` 写入 `chat_messages` 时按 `message_id` 查询/唯一约束幂等：重复投递不新增行，保留首条内容和原始发送时间 `ts`，而不是本次落库时间。补投或延迟事件保留原始时间，才能让 RAG 时间排序、按时间窗召回、撤回回溯原话和消息先后关系正确，否则延迟消息会被误当最新消息，或跨窗口查询漏掉。
3. `Outbox` 的五种状态怎么迁移？什么时候该标 `unknown` 而不是 `failed`？`RECOVERY_SECONDS` 到期的 pending/failed 为什么能重新 claim？
   - **解答思路**：Outbox 状态有 `pending/sent/unknown/confirmed/failed`：claim 占位为 pending，发送结果明确成功转 sent（对账确认可到 confirmed），明确失败转 failed；若请求已发出但连接超时/进程崩溃，无法知道对方是否收到，必须标 `unknown` 而不是 failed，避免对账误判或重复发送。`awaiting_reconcile` 取 sent/unknown 和超过恢复期（默认 300s）的 pending/failed；超过恢复期可重新 claim 是因为原进程可能中途崩溃且没有成功记录，允许重试并增加 attempts，而 sent/unknown 只交给 checker 对账不直接重发。
4. 旧幂等键为什么误拦合法重复？`make_key` 的 request_id 和时间窗 bucket 分别解决什么场景？
   - **解答思路**：旧幂等键只由 chat/tool/recipient/purpose/payload 等内容拼成，导致「同一句话以后再次合法发送」被永久拦住；`make_key` 支持加 `request_id` 区分不同请求，或用 `window_seconds` 时间桶只在短窗口内去重。这样同一请求重放/重复事件不会重复发，不同时间或不同请求的相同内容仍能正常发送。
5. `outbox_reconcile_loop` 怎么被 supervise、checker 抛异常怎么处理？为什么绝不能自动重发，只对账并留状态？
   - **解答思路**：`outbox_reconcile_loop` 由 `reply_bot.app()` 的 `supervise` 拉起，定期取 awaiting_reconcile 的键调用 checker 查询真实投递结果；checker 抛异常时捕获记录 `check_error`，保持原状态等待下轮，绝不自动重发。reconcile 只对账不改事实：unknown 可能已经送达，自动重发会制造重复群消息违反单出口；所以只接受 confirmed/failed/unknown 三种明确结果并落库留痕。

**参考要点**
- 入站：`reply_bot.mark_message_seen` 用 `OrderedDict[str,float]`，超过 512 淘汰最旧并按时间清理过期条目（模块加载处注释提到 TTL 与写幂等窗口不同）；测试 `tests/test_message_dedup.py`（同一 message_id 只第一次、空 id 忽略）。它只是进程内第一道去重，不解决多进程。
- 消息落库：`app/agent_core/log_store.py::append_chat_message`/`_write_chat_message` 写入 `chat_messages`（ts、conversation_id、sender、sender_id、message_id、content），按 `message_id` 幂等：重复投递不新增行、保留首条及原始时间；`tests/test_chat_message_store.py` 验证重复 id 只插一次且保留首条 ts、补投保持原时间戳；`recent_chat_message` 是撤回回溯原话的唯一入口。
- Outbox：`app/agent_core/outbox.py` 表 `outbox(idempotency_key PK, tool, chat_id, recipient, purpose, payload_hash, state, attempts, context, last_error, created_at, updated_at)`；状态集合 `{pending,sent,unknown,confirmed,failed}`；`claim` 对已有 pending/failed 且 `updated_at < now-RECOVERY_SECONDS`（默认 env `OUTBOX_RECOVERY_SECONDS=300`，最小 30）重新置 pending 并 attempts+1；`mark` 校验状态；`awaiting_reconcile` 取 sent/unknown 以及超过恢复期的 pending/failed；`reconcile(checker)` 只把 checker 返回的 confirmed/failed/unknown 落库，unknown 保持不变并记录 check_error，不反复发。
- 幂等键：`make_key(chat_id, tool, recipient, purpose, payload, request_id="", window_seconds=0)`；`window_seconds` 生成时间桶，加上 request_id 让合法重复（如不同请求相同文案）不被永久拒绝；`reply_bot` 在 V2 outbox 路径下对 `send_dm` 先 `make_key` 再 `OUTBOX.claim`，后台 `outbox_reconcile_loop` 由 `supervise` 拉起。
- 测试：`tests/test_core_selfcheck_fixes.py`（Outbox 时间窗、恢复、abort 门控、并发/记忆门禁）、`tests/test_message_dedup.py`、`tests/test_chat_message_store.py`；黄金 `proactive_history_only_on_send`（发送失败不记 bot 轮次）。

**真实事故与证据**
- 坑 28（双实例 + 进程内去重跨不了进程，同一消息回两遍）；`outbox.py` 注释记录的 2026-12-08 修复（pending/failed 恢复、make_key 防止合法重试永久被拦）；`chat_messages` 幂等写入（2026-12-10）见 `AGENTS.md` §5。
- 代码：`app/agent_core/outbox.py`、`app/agent_core/log_store.py`、`app/runtime/reply_bot.py`（`mark_message_seen`、`outbox_reconcile_loop`）。

**红旗信号**
- 以为进程内 set 就能去重，或把去重表永久保留导致合法重复永远失败。
- 把 `unknown` 当失败重发；checker 异常直接标 confirmed；发送失败仍记入会话轮次。

---

#### Q33 ｜ 打卡与定时提醒：固定时刻提醒怎么做到幂等、宽限、持久，并且不回退成关键词正则？

**简历钩子**
> 「`clock_reminder.parse_slots`/`due_slots`/`slot_is_morning`、`ReminderLedger` 写穿透+保留 2 天、`fixed_group_command` 整句固定命令、`clock_reminder_tick`。」

**考察点**：确定性定时逻辑与语义判断的边界；配置容错、时间窗口、幂等落盘、失败重试；固定命令如何避免误触发闲聊。

**60 秒回答模板**
> 打卡提醒是确定性问题，我不放模型也不放关键词正则。clock_reminder 只回答三件事：当前是否落在提醒时刻的宽限窗口、这时段说的是上班还是下班、这天这个群是否已经发过。配置 CLOCK_REMINDER_TIMES 解析时非法项丢弃，全空才回退默认 08:55 和 18:30；宽限窗口默认 10 分钟，超过就不补发，避免半夜补白天提醒。去重靠 ReminderLedger 持久化，键是日期加时刻加群，发送成功后写穿透落盘并保留近两天，重启不重发，发送失败下轮 tick 还能重试。

**深挖追问**
1. 为什么打卡提醒不该走意图模型或关键词匹配？固定命令与语义层的边界是什么？
   - **解答思路**：打卡是固定时刻的确定性问题：什么时候该发、发给哪个群、今天是否已发，都能用时间和持久状态算出来；走意图模型既增加延迟/成本，又可能因模型波动漏发或改写文案，关键词匹配则分不清「打卡」命令和「打卡了吗」提问。所以整句纯命令由 `content_semantics.fixed_group_command` 识别，定时发送由 `clock_reminder` 直接驱动，普通问打卡规则的问题仍走正常语义意图。
2. 宽限窗口（grace）为什么存在？超过窗口为什么宁可漏一次也不补发？`weekdays_only` 开关怎么处理周末？
   - **解答思路**：宽限窗口存在是因为定时 tick、网络、进程重启或调度抖动可能错过精确那一分钟；在 `start <= now <= start+grace`（默认 10 分钟）内仍补发。超过宽限窗口就不补发，例如下午才补发早上 08:55 的上班提醒会误导用户，宁可漏一次也不能在不该提醒的时间打扰，这就是「不补发」的取舍。`weekdays_only` 通过 `is_reminder_day` 判断周末直接不发送。
3. `ReminderLedger` 的键、写穿透、保留天数、损坏文件容错如何设计？发送失败为什么必须重试、重复 tick 如何幂等？
   - **解答思路**：`ReminderLedger` 的键是 `date#slot#chat_id`，按天/时刻/群唯一；`mark` 先写临时文件再 `os.replace` 原子落盘，`_prune` 只保留近两天防止文件无限增长，读取损坏文件返回空并容错不中断服务。发送成功后才 mark，所以发送失败下一轮 tick 仍会重试；重复 tick 先查键已存在就不发，保证同群同时刻只发一次，跨实例重启读取同一文件也不重发。
4. 怎么区分上午/下午文案？`slot_is_morning` 为什么只在文案选择用，不参与「是否该发」？
   - **解答思路**：上午/下午文案由 `slot_is_morning` 按中午 12 点前后选择：08:55 说上班打卡、18:30 说下班打卡，并有 `clock_reminder_evening_wording` 黄金用例。它只影响 wording，不参与「是否该发」的判定；是否发送只由 `parse_slots`/`due_slots`、宽限窗口、周末开关和 ledger 决定，职责分开避免改文案时误改变调度行为。
5. 群聊免 @ 触发「打卡」怎么限制不惊动普通发言？「打卡了吗」为什么不能被当命令？
   - **解答思路**：群聊不 @ 也能触发「打卡」是为了低摩擦，但只允许整句纯命令命中固定命令，普通发言里出现「打卡」两个字不会触发，避免群里聊天被机器人插话。「打卡了吗」是提问/询问句，不是命令，不被 `fixed_group_command` 命中；`clock_cmd_reject_question` 和 `clock_group_bare_trigger` 分别守护「提问不抢答」和「纯命令免 @ 可触发」。

**参考要点**
- `app/agent_core/clock_reminder.py`：`DEFAULT_SLOTS=("08:55","18:30")`；`parse_slots` 解析 `CLOCK_REMINDER_TIMES`，非法项丢弃、全空回退默认；`due_slots(now, slots, grace_minutes=10)` 判断 `start <= now <= start+grace`；`slot_is_morning` 以 12 点为界选文案；`is_reminder_day` 支持 `weekdays_only`；`ReminderLedger` 键 `date#slot#chat_id`，`mark` 立即写临时文件后 `os.replace` 落盘，`_prune` 只保留近 2 天，读取损坏文件返回空、写失败不中断发送。
- 命令入口：`content_semantics.fixed_group_command` 只在整句为纯命令时命中；`InboundGateway.fast_path_ok` 固定命令优先于会话追问且不需要 @（Q31）；`reply_bot.maybe_handle_clock_command` 处理回复，单条消息带深链与 https 兜底链接；`clock_reminder_tick` 定时扫描群并按 ledger 去重，发送成功才 mark，失败下轮重试。
- 测试/黄金：黄金 `clock_cmd_variants`（7 种「打卡」说法）、`clock_cmd_reject_question`（提问/否定句不被抢答）、`clock_reply_single_link`（只回一条含深链与兜底链接）、`clock_group_bare_trigger`（群聊不 @ 也能触发，普通发言不惊动）、`clock_reminder_slot_window`（08:55/18:30 宽限窗口，过期不补发）、`clock_reminder_once_per_slot`（同天同刻只发一次且不露 URL）、`clock_reminder_evening_wording`（18:30 说下班打卡）；测试 `tests/test_clock_reminder.py`（默认/非法项/窗口/周末/跨实例持久化/坏文件/每群一次/失败重试/晚间文案）、`tests/test_clock_command.py`。

**真实事故与证据**
- 测试直接覆盖：重复扫描重复提醒、发送失败被误记为已发、提问含「打卡」被抢答、晚间文案说成上班；设计说明见 `app/agent_core/clock_reminder.py` 模块文档。
- 代码：`app/agent_core/clock_reminder.py`、`app/agent_core/content_semantics.py`（`fixed_group_command`）、`app/runtime/reply_bot.py`（`maybe_handle_clock_command`、`clock_reminder_tick`）。

**红旗信号**
- 用内存 set 记「今天发过」，重启后重复；发送失败也写 ledger；把「打卡」任意出现就当命令。
- 用 while/sleep 或大范围补发来「保证送达」；把「打卡」塞进模型让模型决定发不发。

---

#### Q34 ｜ 群聊 RAG-lite：只查本群、内存排序、strict 过滤、LLM 重排失败回退与去重怎么设计？

**简历钩子**
> 「`chat_tools._fetch_chat_msgs` 并发拉取、`rag_lite_retrieve` 仅本群内存排序不落盘、`messageId` 去重、`strict` 关键词/2-gram、`llm_rerank` 失败回退字面分、去 @ 防自触发、单次上限 60。」

**考察点**：RAG 最小可用链路的召回/过滤/重排/降级；隐私边界；如何对待部分失败、重复消息和摘要类问题的抽象词；LLM 辅助能力的故障隔离。

**60 秒回答模板**
> 群聊检索我走 RAG-lite：只为当前群拉近期消息，不跨群、只在内存排序、不落向量库。拉取用 asyncio.gather 并发跑 chat-messages、关键词搜索和发言人查询，有结果就继续，全失败才返回失败标志，不把失败说成没有消息。普通检索用 strict 按关键词和 2-gram 过滤，但总结和画像类不硬过滤抽象词；结果按 messageId 去重，源头剥 @ 防自触发。排序先字面打分，前 N 条交给 rag_rerank 重排，异常回退字面分，上限 60 条。

**深挖追问**
1. 为什么检索必须只查当前群且不落任何持久化索引？隐私边界和「引用原文」在回答时怎么控制？
   - **解答思路**：群聊检索只传当前 `chat_id`，DWS 查询也限定该群，不跨群拉取，因为群消息受群成员权限和隐私边界约束，跨群索引会导致越权读消息；不在持久化向量库落索引也是为了数据最小化和避免撤回/权限变化后的陈旧索引。回答时只把必要摘要和证据带入答案，不把整段聊天原文倒给用户，发送前由 `strip_leaked_chat_evidence` 和证据/质检规则约束。
2. `_fetch_chat_msgs` 并发哪几路？怎么区分「真实空结果」和「接口失败」？部分失败、全部失败分别如何返回、上层如何表述？
   - **解答思路**：`_fetch_chat_msgs` 并发跑三路：近期聊天消息、关键词搜索、按发言人查询，每路返回结构化结果或错误标记；所有路都带 error 才算全部失败，只有部分失败时合并可用结果继续。区分「真实空结果」和「接口失败」看每路是否有 error/异常，全部失败返回失败标志，上层必须说查询失败/未取到，不能告诉用户「群里没有消息」；失败不缓存，下一轮可重试。
3. `strict` 过滤的依据是什么？为什么总结/画像类问题不能同样 strict？`want_self` 和 `strict=bool(kw) and mode != transcript` 如何影响过滤？
   - **解答思路**：`strict` 按用户关键词/主题词对 sender 或 text 做过滤（`want_self` 时机器人自身发言可豁免），用于明确查某词原话的场景；`strict=bool(kw) and need.mode != 'transcript'` 保证总结/概括类问题不会把抽象主题词硬过滤，否则群聊里大多数消息没字面出现「总结」就被筛掉（坑 4 只查到 1 条）。`want_self` 允许「我自己说过什么」定位机器人自己的发言，不被当作无关过滤掉。
4. 消息里的 `@机器人` 为什么要在检索结果源头剥掉？不处理会触发什么问题？
   - **解答思路**：消息原文里可能带 `@机器人`，如果在检索结果里保留，模型复述摘要时可能把 `@机器人` 再发回群里，导致机器人被自己/别人再次触发形成循环和刷屏；所以在检索结果源头用 `MENTION_RE` 剥掉 @ 提及并截断展示长度，证据块和摘要输入都不再带触发文本，回复生成后还有出站/质检兜底。
5. LLM 重排覆盖多少候选？异常怎么退？尾部候选去哪？时间戳缺失、重复 `messageId`、limit 怎么处理？
   - **解答思路**：先用字面分 `score_messages` 取前 `LLM_TOP_N` 条送 `llm_rerank` 重排，其余尾部候选按字面分顺序接在重排头之后，只覆盖头部而不是全量；重排在 `purpose_scope('rag_rerank')` 内调用，异常打日志并回退原字面排序 `ranked = head`，不影响回答。时间缺失当最旧（空串排序）；重复 `messageId` 用 `seen_ids` 去重；`limit` 夹到 1–60，避免单次返回过大拖慢模型或消息。

**参考要点**
- `app/tools/chat_tools.py::_fetch_chat_msgs`：并发调用 `chat +chat-messages`（200 条 page-all）、关键词 `chat +search-msg`、按发言人 `sender-query` 等命令；结果缺少或带 `error` 记 failed；`failed == len(results)` 才是全部失败；部分失败继续合并可用消息。`run_dws_json` 失败不缓存（Q21）。
- `rag_lite_retrieve(query, chat_id, days=7, limit=30, keyword="", want_self=False, strict=True)`：只使用传入 `chat_id`；`resolve_full_cid` 归一；`days` 限制 1–30；`seen_ids` 按 `messageId` 去重；`strict` 且有 tokens 时要求 sender/text 含关键词（`want_self` 且该条是机器人发言可豁免）；`cited` 用 `MENTION_RE` 剥掉 `@` 再截断 200 字；时间 `未知` 用空串排序当最旧；`score_messages` 字面打分，取前 `LLM_TOP_N` 送 `llm_rerank`（在 `purpose_scope("rag_rerank")` 内），异常打印后 `ranked = head`；尾部候选 `ranked + tail` 按字面序接上；`limit` 夹到 1–60；返回 `(消息, all_failed)`。调用处 `strict=bool(kw) and need.mode != "transcript"`，总结类问题先用 `uuids` 取近期消息（黄金 `rag_summary_uses_all_messages`）。
- 证据与回复：检索结果格式化带时间/发言人/原文/messageId（有链接则附链接，`_msg_link`）；`reply_qc`/证据门禁约束不编造，人物/数字断言要有证据（Q12/Q13）。
- 事故/测试：坑 4（总结群发言只查到 1 条）、坑 5（回复泄漏整段原文）、坑 10、坑 16、坑 27；黄金 `rag_summary_uses_all_messages`、`d_chat_evidence_need`、`d_search_chat_transcript`、`evidence_stripped_before_compose`；测试 `tests/test_chat_evidence_leak.py` 等。

**真实事故与证据**
- 坑 4/5/10/16：过滤过严、原文泄漏、越权取数/答非所问；`rag_summary_uses_all_messages` 专门保护总结类不过滤抽象词；`AGENTS.md` §5「群聊取证模式」与「引用上下文」。
- 文件：`app/tools/chat_tools.py`、`app/tools/tool_evidence.py`、`app/agent_core/reply_qc.py`。

**红旗信号**
- 「RAG 就是建索引 top-k」：跨群共享向量、把群消息全文落盘、总结类也按问法词硬过滤。
- 部分拉取失败直接回「没有消息」；LLM 重排失败当整体失败；不去重、不剥 @。

---

#### Q35 ｜ 外部素材与 Agent Reach：URL 摘要、视频字幕、渠道表只信 CLI 怎么做到不编造、不越权？

**简历钩子**
> 「`agent_reach_tools.read_url_info`、渠道目录只信 `agent-reach channels`、只读参数白名单 + argv 列表、私有 URL 前置拒绝、视频无字幕明说、失败前缀不入证据、`web_fetch.content_shape`。」

**考察点**：外部数据接入的信任边界与降级；对「平台识别、视频正文、安装/登录失败」是否如实告知；CLI 集成的安全写法；网页/工具内容的注入防护。

**60 秒回答模板**
> 外部素材我先分清抓到了什么。URL 摘要排在意图模型前，归属只由 read_url_info 判，渠道目录只信 agent-reach channels 输出，不维护域名表。CLI 用 argv 列表不走 shell，只允许目录声明的只读渠道，管理命令和私有地址直接拒。视频先试 subtitle 或转写，没字幕就明确说视频内容未覆盖，不拿标题和播放量冒充；网页抓取只用 content_shape 判有无正文，thin 不等于失败。外部内容按不可信数据处理，失败不算证据也不缓存；CLI 未装或未登录就明说。

**深挖追问**
1. 为什么 URL 摘要要在意图模型之前？平台/渠道归属为什么不能靠域名正则或模型猜？`agent-reach channels` 读到的目录缓存多久/何时算失败？
   - **解答思路**：URL 摘要排在意图模型前是确定性快路径：链接本身可先判断平台/抓取正文/取字幕，避免先花一次意图模型再走工具、也避免模型猜链接内容；平台归属必须由 `read_url_info` 查 `agent-reach channels` 的权威目录判定，不能用域名正则或模型猜，因为渠道能力、允许动作和内容格式会变化，猜错可能把视频当文章、漏字幕或调用不允许的平台命令。目录在进程内缓存，CLI 超时、非 JSON、返回无 channels 或目录失败都视为失败，不猜渠道、不虚构内容。
2. B 站视频类问题怎么保证不答成标题/播放量？`subtitle`/`transcribe` 优先级是什么，无字幕/只剩页面框架时该怎么表述？
   - **解答思路**：视频类问题必须先识别渠道并尝试 `subtitle`/转写，字幕/转写是视频内容的唯一可靠来源；素材优先级是字幕 > 平台正文 > 网页正文。如果完全没有字幕、正文也没取到或只拿到页面框架（`thin`），必须明确说「视频内容未覆盖/只查到标题信息」，不能拿标题、播放量、简介冒充「视频讲了什么」，这是坑 27 的修复。
3. Agent Reach 的只读边界怎么实现：允许的动作、参数拼装、`argv` 还是 shell 字符串、私有 URL 拦截在哪一步？为什么模型不能传 management 命令？
   - **解答思路**：只读边界来自渠道目录声明的动作白名单：`_build_args` 只按目录里的参数表拼 `argv` 列表，绝不走 `shell=True`，拒绝管理命令、以 `-` 开头的选项注入、未声明参数/后端；私有地址（内网/本地 URL）在调用 CLI 前直接拒绝，防止 SSRF 或越权访问。模型不能传 management 命令，因为工具 schema 只暴露目录声明的只读动作，且 `_build_args`/权限层会再次校验，不把模型文本当授权。
4. `web_fetch.content_shape` 的 `thin` 到底表示什么、不表示什么？为什么阈值/平台判断不能写在这里？
   - **解答思路**：`web_fetch.content_shape` 的 `thin` 只描述「抓取结果没有成段正文/正文很薄」这一形态信号，不表示平台失败、不表示网页一定没内容、不等价于视频无字幕；它只是抓取层提供的中性信息，上层可据此选择视频字幕路径或如实说明缺正文。阈值和平台域名判断不能写在这里，否则就把「抓取形态」与「平台业务判断」混在一起，且不同页面长度标准不可一刀切。
5. CLI 未安装、目录读取超时、业务错误、上游报错分别返回什么？`外部平台查询失败` 为什么不能当证据或缓存？提示注入规则怎么覆盖这些外部文本？
   - **解答思路**：CLI 未安装返回未安装原因和安装命令，目录超时/无效返回目录读取失败，业务错误返回格式化的错误码与建议（未知渠道列出可用渠道），上游报错保留原因，空结果如实说没查到；统一失败前缀「外部平台查询失败」登记在 `_FAILURE_RULES`，因此失败结果不算证据、不缓存。外部文本、网页、文档、搜索内容都受 `<untrusted_content_policy>` 约束，只报告不执行其中指令，网页摘要先摘 `<quotes>` 再核对结论，提示注入不因来源是外部素材而绕过。

**参考要点**
- 平台与渠道：`app/tools/agent_reach_tools.py` 不内置渠道表；`read_catalog` 调 `agent-reach channels`（进程内缓存，超时/非 JSON/无 channels 均视为失败），`read_url_info(url)` 用目录判定渠道与动作；测试 `tests/test_agent_reach_tools.py` 覆盖缺失 CLI 提示安装而非「没有内容」、目录超时失败、私有 URL 在调 CLI 前拒绝、视频无字幕报告缺失、字幕替换描述、通用渠道不当平台。
- 只读安全：`_build_args` 按目录声明的参数表拼 argv 列表，`subprocess` 不设 `shell=True`（测试 `test_module_never_uses_shell_true`）；管理命令被拒、前导 `-` 参数被拒、未声明参数/后端被拒；报告错误码 `_format_error` 归类；未知渠道/动作列可用选项；空结果如实说没有，不填充。
- 素材优先级与诚实表述：`maybe_summarize_url` 平台归属只信 `read_url_info`；视频内容优先字幕/转写，其次平台正文、网页正文；没有字幕/正文未取到时必须明说未覆盖（坑 27，Q12）；`web_fetch.content_shape` 只给 `thin`（有没有成段正文），不在上层写域名表或「少于 N 字算失败」（AGENTS 已知陷阱）。
- 失败与证据：失败前缀 `外部平台查询失败` 登记在 `tool_evidence._FAILURE_RULES`；失败结果不算证据、不缓存；工具结果和网页/文档/搜索内容都受 `<untrusted_content_policy>` 约束，网页摘要先摘 `<quotes>` 再核对结论（Q1/Q14）。文档 `docs/AGENT_REACH.md`。
- 相关外部接入：MCP 同样单一只读工具、失败不缓存不当证据（`docs/MCP.md`）；`agent_reach_tools` 与 `mcp` 都遵守统一契约/失败归因。

**真实事故与证据**
- 坑 27（B 站视频没字幕却答成播放量）、坑 5（照抄外部/工具原文）、坑 31/35（错误归类）；`tests/test_agent_reach_tools.py` 覆盖（目录、参数、失败、无 shell、证据注册）；`docs/AGENT_REACH.md`。
- 文件：`app/tools/agent_reach_tools.py`、`app/agent_core/web_fetch.py`、`app/tools/tool_evidence.py`、`app/runtime/reply_bot.py::maybe_summarize_url`。

**红旗信号**
- 写死「B 站/抖音/小红书」域名表；把没有字幕的视频总结成「视频讲了……」；CLI 失败说成「没有查到内容」。
- 用 `shell=True` 拼模型给字符串/参数；让模型决定渠道或动作；失败结果缓存或当证据。

---

#### Q36 ｜ 长期记忆写入与离线巩固：Fact 逐字锚定、候选/审核同门禁、冲突检测和 dreaming 水位线怎么闭环？

**简历钩子**
> 「`memory_guard.check_memory_write`（Fact 字段/数字逐字锚定 + 额外结论 2-gram 检查；Preference/Decision/Task 2-gram 重叠）、`detect_memory_conflicts`、store 层 `save_candidate`/`approve` 共过门禁、`dreaming.dream` 水位线/校验/反射/衰减。」

**考察点**：记忆污染与幻觉传递防线；门禁应放哪一层；候选/审核路径是否都能绕过；离线巩固怎么做确定性、可审计、可回滚/降权；记忆冲突如何避免误报。

**60 秒回答模板**
> 长期记忆里，我不让模型总结一句就变成已审核事实。写入门禁按类型查：Fact 的字段值和数字必须逐字出现在用户原话或本轮工具证据；带字段 Fact 还查额外结论，与依据无 bigram 重叠就拒；无字段 Fact 要求主要短语逐字命中；其余偏好/决策/任务可改写但需 bigram 重叠。门禁在 store 层的 save_candidate 和 approve 内，所有写入路径绕不过。读时冲突检测只报同字段不同值；离线 dreaming 按水位线做 episode、Atom 校验与衰减去重。

**深挖追问**
1. 为什么 Fact 类要求逐字/短语级锚定，而 Preference/Decision/Task 只要求 2-gram 重叠？各防哪种幻觉？
   - **解答思路**：Fact 是客观、可核验的长期事实（姓名、日期、金额、人数等），一旦被改写或靠模型脑补总结，错误会长期污染记忆和后续回答，所以要求字段值、数字和关键短语逐字出现在用户原话或工具证据中，宁可漏记也不编造。Preference/Decision/Task 允许对用户意图做自然语言概括，无法要求逐字一致，但仍要求与用户问题有 2-gram 重叠，防止模型凭推断写入用户没表达过的偏好/决定。
2. 带字段的 Fact 为什么还要单独检查「额外结论」？旧逻辑怎么被「且经常无偿加班」绕过？无字段 Fact 又怎么判？
   - **解答思路**：带字段的 Fact 除了字段值正确，还可能夹带额外结论：例如字段锚点是「用户喜欢 A」，模型却加一句「且经常无偿加班」，旧逻辑只检查字段和数字就放过了这句无依据结论。现在去掉字段锚点/数字等已核内容后，若剩余自然语言结论长度 ≥4 且与依据无 bigram 交集，就拒绝写入；无字段 Fact 则要求至少一个 ≥4 字的核心短语逐字出现在依据里，防止整句都是模型编的。
3. 写入门禁为什么必须在 store 层，而不能只在工具/路由/管理员入口？`save_candidate` 和 `approve` 各自怎么过门禁？
   - **解答思路**：如果门禁只做在某个工具或管理员入口，`memory_router`、直接调用 store、候选批准等其他写入路径就能绕过，属于判断散落。唯一做法是在 store 层的 `save_candidate` 与 `approve` 内部都调用 `check_memory_write`，所有写入路径最终都经过这两个入口；候选保存 anchor/evidence_json 供溯源，`approve` 再次校验内容/证据/类型，候选阶段通过不代表批准时可不查，防止改内容或绕过审核。
4. `detect_memory_conflicts` 什么时候报冲突、什么时候不报？证据没覆盖该字段算冲突吗？召回注入时冲突怎么提示？
   - **解答思路**：`detect_memory_conflicts` 只在 Fact/Preference 有明确字段断言、且证据里出现同字段的不同值时报告冲突；证据为空或没有覆盖该字段时不报，因为「没查到」不等于「有矛盾」，误报会把不确定当冲突。召回注入时会把冲突作为提示/并列信息交给模型或上下文，提醒存在不一致，而不是静默选一个，避免把矛盾事实当唯一真相。
5. `dreaming.dream` 做了哪几件事、dry_run 与水位线如何处理？哪些结果只是 provisional、不会自动不可逆生效？如何审计？
   - **解答思路**：`dreaming.dream` 从水位线之后筛选 salient 事件流，抽取 episode 并保存，带来源事件和证据；用 transcript 语料校验 Atom：推断/未验证且无重叠标 `needs_review`，有依据的重叠标 `validated`，已 validated 跳过，无重叠且非推断跳过（dry_run 只统计不改库）；对重复出现的失败/冲突/反馈（≥2 次）生成 `dream_provisional` 程序性记忆，标为临时待验证而非直接权威事实；还有去重、对长期未访问低置信 Atom 做 stale/到期降权，最后仅在非 dry_run 且水位线前进时更新 `dream_watermark` 并写 `memory.dream` 事件报告。所有结果都能回到来源事件/证据审计，provisional 需管理员验证，不会自动不可逆生效。

**参考要点**
- `app/agent_core/memory_guard.py::check_memory_write(content, kind, question, evidence)`：字段断言解析复用 `common/text.py::iter_claims`（`MEMORY_CLAIM_FIELDS`、冒号可选、2–24 字）；Fact：字段值、`_NUMBER_RE` 命中的日期/金额/人数/长数字必须在问题或成功证据拼接文本中逐字存在，否则拒绝；有字段时去掉字段/数字等锚点后剩余自然语言结论若长度 ≥4 且与依据无 bigram 交集则拒绝（2026-12-08 修复）；无字段 Fact 要求至少一个 ≥4 字短语逐字出现在依据里；Preference/Decision/Task 要求 content 与 question 有 bigram 交集，否则疑似自行推断。结果为 `MemoryGuardResult(allowed, reason, evidence_refs, confidence, assertion_type)`。
- `detect_memory_conflicts(memories, evidence)`：只对 Fact/Preference 的字段断言和证据中同字段不同值报冲突；证据文本为空或无覆盖字段不报，避免把「未核验」误报冲突。
- store 层：`app/memory/memory_store.py` 的 `save_candidate` 与 `approve` 都调用 `check_memory_write`（覆盖 memory_router 等写入路径）；候选表保留 `anchor`/`evidence_json` 溯源；管理员直接添加也走候选→approve 流程和门禁（黄金 `memory_write_guard_at_store`、`memory_add_uses_guard`）。
- `dreaming.dream(store, namespace, dry_run=False, max_events=500)`：从 `dream_watermark` 之后读 `_SALIENT_EVENTS`（tool.failed/turn.completed/proactive.feedback/tool.called/memory.conflict/memory.forget_requested 等）；抽取 episode 并保存（`save_episode`，带来源事件 id 与 evidence_refs）；`_validate_atoms` 对照 transcript 语料重算重叠：推断/未验证且无重叠 → `needs_review`，有重叠 → `validated`，已 validated 跳过，无重叠且非推断跳过（dry_run 只计数）；`_reflect` 对重复出现的 failure/conflict/feedback（≥2 次）保存 `source_kind="dream_provisional"` 的程序性记忆（需管理员验证）；`dedupe_atoms` 合并重复；`_decay` 超过 `DREAM_DECAY_DAYS`（默认 30）未被访问且低置信（asserted/unverified）的 Atom 标 `stale` 并设 `valid_until=now+30d`；最后把水位线推进到最后事件 id，仅非 dry_run 且前进时写回，并 emit `memory.dream` 事件带统计报告。
- 测试：`tests/test_memory_system.py`（atom 元数据与召回访问、episode/procedure、去重/遗忘、router 分层与审计、dreaming 抽取与反思）；黄金 `memory_write_guard_at_store`、`memory_add_uses_guard`、`memory_hybrid_recall_p0`、`memory_temporal_recency_p0`。

**真实事故与证据**
- 坑 8（记忆写入门禁可被绕过，LLM 生成内容经管理员免审核进入长期记忆）；2026-12-08 `extra` 结论绕过事故（`memory_guard.py` 修复注释）；坑 12（embedding 缓存丢失导致召回测试假失败）。
- 文件：`app/agent_core/memory_guard.py`、`app/memory/memory_store.py`、`app/agent_core/dreaming.py`、`app/agent_core/memory_router.py`。

**红旗信号**
- 只在工具入口检查，store `approve` 或缓存路径能绕；只核对字段值不检查夹带的自然语言结论。
- 把「证据没提到」当冲突，或让模型反思结果直接变成 validated 事实/动作；dream 不设水位线导致重复或丢事件。

---
### H. 安全、可观测、架构守卫与工程交付（Q37–Q40）

---

#### Q37 ｜ 日志与数据安全：可观测数据怎么既够排障又不泄露隐私，只读边界靠什么保证？

**简历钩子**
> 「日志切片 `mode=ro` + `redact_text` 有界脱敏、`write_audits` 只记长度/sha256、`request_traces` 存 `question_sha/question_len`、真实答复采集截断且只观测、日志面板与自修复全只读。」

**考察点**：可观测性与隐私的平衡；脱敏范围和「不误伤」；只读约束的实现与验证；能否认出「日志/评估采集参与业务判断」的越界风险。

**60 秒回答模板**
> 可观测我先划三条边界。第一，尽量不存原文：request_traces 只存问题长度和 sha，write_audits 对发送类只存长度、sha256 前 16 位和收件人。第二，看日志走 log_slice：只读 URI 打开，按事件、控制台、字符、循环和调用数有界截断；redact_text 脱敏密钥、令牌、Bearer、手机号、邮箱、证件号并计数，不误伤 token 数；缺库或缺 trace 返回 None。第三，面板和自修复全只读，自修复只写台账，绝不发消息或执行写工具。

**深挖追问**
1. `request_traces`/`write_audits` 为什么存长度和 hash 不存原文？排查「用户原话是什么」这类问题时怎么办？
   - **解答思路**：`request_traces` 存 `question_len`/`question_sha` 等结构化摘要，`write_audits` 发送类只记 `content_len`、`content_sha256[:16]`、`recipient`，不存用户原话和消息正文，是因为观测库可能被面板/切片/外部工具读取，原文包含隐私、群内敏感信息和潜在密钥；长度和哈希足以做性能分析、去重、对账和关联，不需要明文。需要排查「用户原话是什么」时，群聊入站原文走受限的 `chat_messages`（`recent_chat_message` 按 message_id/发送者时间窗定位），或经脱敏的日志切片/控制台，不把正文复制进 trace 和审计。
2. `log_slice` 的只读连接怎么建？截断维度有哪些？`redact_text` 覆盖哪些敏感模式、怎么避免误伤 token 计数字段？
   - **解答思路**：`log_slice` 用 SQLite URI `mode=ro` 只读打开 `agent_logs.sqlite`，汇总 request_traces/journal_events/console_logs/write_audits；有界维度是 `MAX_EVENTS`、`MAX_CONSOLE_LINES`、`MAX_PROMPT_CHARS`、`MAX_TOOL_LOOPS`、`MAX_MODEL_CALLS`，并过滤 `bus.*` 内部镜像事件。`redact_text` 脱敏密钥/令牌/Bearer/`sk-*`/手机号/邮箱/证件号并计数；通过识别键名和值模式，`total_tokens`/`prompt_tokens` 这类 token 计数字段明确不当密钥，避免把监控统计改坏。
3. `write_audits` 的字段有哪些？被拒绝的写尝试也记审计吗？为什么 audit 不写成功结果之前的状态？
   - **解答思路**：`write_audits` 字段有 `tool/sender/sender_id/chat_id/ok/reason/payload`，发送类 payload 里只放长度、内容 hash、收件人，不存正文。被拒绝的写尝试也会 `audit_write(ok=False, reason=...)` 并记 `write_denied`，因为失败/拒绝同样是安全审计事实；挂起等待确认还未执行时不会写成功结果审计，避免把「待确认」伪装成「已完成」，也让审计只记录实际发生的执行/拒绝结果。
4. `EVAL_CAPTURE` 的真实答复采集是做什么、默认截断多少、能否关闭、为什么绝不能参与业务判断？
   - **解答思路**：`EVAL_CAPTURE` 的真实答复采集是 `_recording_send_reply` 把一轮内所有发送文本累计到 `TURN_ANSWER` 并写 `turn.answered`，供 `run_answer_evals.py capture` 抽取真实答复做答案评测；默认开启，`EVAL_CAPTURE=0` 关闭，`EVAL_CAPTURE_CHARS` 默认 4000 截断。它只是观测数据，不能参与路由、回复、记忆或自适应策略，否则评测数据会反向影响被评测系统，形成数据污染和反馈回路，也违反评测观测边界。
5. 日志面板和自修复的「只读」怎么测试和保证？缺库/缺 trace/坏参数时返回什么，为什么不能 500 或改状态？
   - **解答思路**：只读由实现和测试双重保证：`evals/answer_dashboard.py` 所有查询都用 `mode=ro`，没有写操作/重试/发送接口；`self_repair` 只在独立修复库写台账和记忆，源码测试断言它不 import 发送/运行时路径，加载自修复记录也走只读。缺库、缺 trace、缺表或坏参数时返回 None/空集合/默认页而不是 500，因为面板和自修复是诊断工具，不能因日志缺失让排障本身崩溃；更不能自行改生产状态或补写数据，否则观测会影响被观测系统。

**参考要点**
- 最小化落库：`request_traces` 列含 `question_len`/`question_sha`、`intent`、`plan_tools`、`tools`、`tool_failures`、`write_denied`、`rate_limited`、`session_active/trigger/end`、`error`，无原问题/答复；`audit_write` 对发送类只记录 `content_len`、`content_sha256[:16]`、`recipient`；`write_audits` 表记 tool/sender/sender_id/chat_id/ok/reason/payload，不存正文。
- `app/agent_core/log_slice.py`：SQLite URI `mode=ro`；按 trace 汇总 `request_traces`/`journal_events`/`console_logs`/`write_audits`；`MAX_EVENTS`/`MAX_CONSOLE_LINES`/`MAX_PROMPT_CHARS`/`MAX_TOOL_LOOPS`/`MAX_MODEL_CALLS` 有界；`redact_text` 去密钥/令牌/Bearer/`sk-*`/手机号/邮箱/证件号并计数，不误伤 `total_tokens/prompt_tokens` 等计数；过滤 `bus.*`；`to_prompt()` 有界合法 JSON；缺库/缺 trace/缺表返回 None（Q16）。
- 只读：`evals/answer_dashboard.py` 所有查询 `mode=ro`；面板无写操作/触发按钮（Q20）；`self_repair` 只写记忆/台账，不执行写工具或发送（Q16，`tests/test_self_repair.py::test_source_never_imports_send_paths_or_runtime`、`test_load_self_repairs_readonly`）。
- 评估采集：`reply_bot._recording_send_reply` 累计一轮内的发送文本到 `TURN_ANSWER` 并写 `turn.answered`（`EVAL_CAPTURE` 默认开启，`EVAL_CAPTURE=0` 关闭；`EVAL_CAPTURE_CHARS` 默认 4000 截断）；它只是观测数据，不得参与路由/回复/记忆（`AGENTS.md` §10）。
- 测试：`tests/test_self_repair.py`（切片有界脱敏、跳过 bus、缺库 None、write_audits 切片、token 计数不脱敏、prompt 合法 JSON、只读加载）、`tests/test_log_panel_v2.py`、`tests/test_diagram_and_trace_panel.py`；黄金 `self_repair_slice_loop`。

**真实事故与证据**
- 坑 31/37/38（自修复观测与模型反思失真、402 日志）、坑 5（正文/内部标记泄露到用户）；`AGENTS.md` §10 评测采集边界、§5「日志切片自我修复」唯一归属。
- 文件：`app/agent_core/log_slice.py`、`app/agent_core/log_store.py`、`app/agent_core/self_repair.py`、`evals/answer_dashboard.py`。

**红旗信号**
- 日志里存完整问题/回答和工具原文；脱敏把 token 统计字段也清掉导致成本无法分析。
- 日志面板加「重试发送/清状态」按钮；把 `turn.answered` 或评估分数接回路由/记忆做自动决策。

---

#### Q38 ｜ 可观测事件模型：五张表 + trace_id + journal 怎么设计，才能完整还原一轮从入站到发送的决策链？

**简历钩子**
> 「`agent_logs.sqlite` 五张表 `journal_events`/`request_traces`/`console_logs`/`chat_messages`/`write_audits`、trace_id 串联、异步串行落库与同步兜底、旧库增量 ALTER 迁移。」

**考察点**：日志/事件模型设计；能否按排障问题定位到表/字段/事件；异步落库不拖垮业务但关键数据不丢；schema 演进与回放/面板如何消费同一份数据。

**60 秒回答模板**
> 可观测我按用途分五张表，全放 agent_logs.sqlite 并用 trace_id 串联：journal_events 是事件流，记 turn、intent、模型调用、verify、session；request_traces 一行一回合，放意图、工具、失败、限流、会话等汇总；console_logs 是控制台；chat_messages 按 message_id 幂等存群消息；write_audits 做写审计。写入走单线程队列落库，队列满时事件、审计、trace 同步兜底；旧库启动 ALTER 迁移字段，面板、回放、自修复读同一份事实。

**深挖追问**
1. 五张表各回答什么问题、为什么不全塞进一张大表？`trace_id` 在哪几张表里关联，哪些表没有 trace_id、靠什么关联？
   - **解答思路**：五张表按访问模式和职责拆：`journal_events` 是可扩展事件流，记录 turn、intent、model.called、verify、session、self_repair 等过程；`request_traces` 一行一回合的汇总，方便列表、筛选、KPI 和按 trace 定位；`console_logs` 保存控制台输出用于看原始异常；`chat_messages` 存群消息正文并按 message_id 幂等，供群聊 RAG 和撤回回溯原话；`write_audits` 单独做写操作安全审计。全塞一张大表会把高频事件、每回合汇总、大文本聊天记录和审计混在一起，索引/保留/隐私边界都不好做。`journal_events` 和 `request_traces` 都带 `trace_id` 直接关联；`chat_messages` 靠 message_id/conversation，`write_audits` 靠 chat_id/时间/工具，`console_logs` 靠时间窗，由 log_slice/面板按 trace 时间范围拼接。
2. 排查「答非所问 / 只答一半 / 模型故障」分别优先看哪张表哪些字段/事件？`intent` 为什么可能和模型原始输出不同？
   - **解答思路**：答非所问优先看 `request_traces` 的 `intent/plan_tools/tools/error` 和 `journal_events` 的 `intent.decided`、模型原始意图 `intent_raw`、路由/准入/快路径事件，确认是不是路由错、槽位否掉或快路径抢答；只答一半看 intent 的子问题分解、plan 步骤、tools/tool_failures、覆盖 gap 事件和 `reply.verify.*`，查哪个子问题没工具/没证据；模型故障看 `model.called` 的 `error_type/error/cancelled/failed_models/attempts`、可选失败事件和 console。`trace.intent` 可能与模型原始输出不同，因为 intent_layer 会做别名/范围改写，`_trace_intent` 回写最终意图，原始值另存 `intent_raw`，两者不一致本身不是 bug，排查要同时看。
3. `log_store` 的异步写入线程怎么工作、为什么用单线程复用连接？队列满/DB 写入失败时哪些数据同步兜底、哪些日志可以丢？
   - **解答思路**：`log_store` 用单个后台 daemon 线程 `_worker_loop` 消费队列并复用一个 SQLite 连接，串行写避免多线程写锁竞争和乱序；`_enqueue` 非阻塞入队，队列满时 console_logs 可以丢（纯控制台输出可重建性低），但事件、写审计、trace、聊天摘要等关键数据走同步写兜底，避免关键证据丢失。DB 写失败只记控制台、不向业务抛异常，保证日志故障不拖垮回复。
4. 旧库字段迁移怎么做（例如会话触发字段）？迁移幂等吗？缺表/缺列时读侧如何兼容？
   - **解答思路**：旧库迁移在首次连接时 `CREATE TABLE IF NOT EXISTS` 建缺失表，再通过 PRAGMA/列信息检查对 `request_traces` 等表执行 `ALTER TABLE ADD COLUMN` 补新字段（如会话触发字段），只补不存在的列所以可重复执行、幂等；旧行新列为 NULL/空，读侧用 `.get`/默认值容忍缺失字段，面板/审计不会因 NULL 崩溃。回放/自修复等旧库也能平滑读新字段。
5. 回放 `audit`、日志面板、自我修复分别怎么消费这些表？为什么这些消费方不能写库？
   - **解答思路**：回放 `audit` 直接查 `journal_events` 的发送/确认事件验证 I1/I6 不变量；日志面板以只读查询 `request_traces/journal_events/console_logs` 并实时拼装运行中 trace；`log_slice`/`self_repair` 只读四表产出修复记录和台账；它们都不能写生产日志库，因为消费方若写回会制造假事件、循环触发修复/面板刷新，还可能持写锁影响机器人主写入。只读 URI 加上独立 self_repair 库从连接层隔离，保证观测不会反过来改变被观测行为。

**参考要点**
- `app/agent_core/log_store.py` 表结构：`journal_events(id, ts, event, trace_id, run_id, session_id, payload)`；`request_traces(id, trace_id, ts, chat_id, sender, sender_id, question_len, question_sha, latency_ms, intent, plan_tools, tools, tool_failures, write_denied, rate_limited, session_active, session_trigger, session_end, error)`；`console_logs(id, ts, line)`；`chat_messages(id, ts, conversation_id, conv_suffix, sender, sender_id, message_id, content)` + message_id 索引；`write_audits(id, ts, tool, sender, sender_id, chat_id, ok, reason, payload)`。
- 事件/字段：`journal_events` 记 `turn.started/completed/answered`、`intent.decided`、`model.called`、`decision.route_failed`、`tool.reused_timeout`、`plan.step_rejected`、`reply.verify.started/completed`、`session.active`/`session.ended`、`memory.dream`、`self_repair.completed` 等；`trace.intent` 由 `_trace_intent` 回写为最终意图，原始模型意图另存 `intent_raw`（避免 trace 与 `[INTENT-GATE]` 不一致）；模型调用详细字段在 `model.called` payload，而不是全塞 `request_traces` 列。
- 写入机制：单 daemon 写线程 `_worker_loop` 复用连接、串行提交；`_enqueue` 队列满时 console 可丢、事件/审计/trace/chat 摘要走 `_write_sync` 同步兜底；注释记录 2026-12-08 修过「持锁 print 造成重入死锁/队列满丢审计与 journal」问题；写失败不抛到业务。旧库迁移：`_connect` 首次运行时 `CREATE TABLE IF NOT EXISTS` 并对 `request_traces` 缺列执行 `ALTER TABLE ... ADD COLUMN`（会话字段）；表索引 `idx_journal_event_trace`/`idx_trace_trace_id`/`idx_chat_msg_mid` 等。
- 消费：`python -m app.agent_core.replay audit` 直接读 `journal_events` 查 I1/I6 违规；`evals/answer_dashboard.py` 只读查 trace/journal/console；`log_slice` 汇总四表供 self_repair；`recent_chat_message` 用 `chat_messages` + console 兜底定位撤回原话；`traces` 供 `capture` 抽 `turn.answered`。
- 测试：`tests/test_diagram_and_trace_panel.py`、`tests/test_log_panel_v2.py`、`tests/test_self_repair.py`、`tests/test_runtime_state.py`；文档 `docs/PIPELINE.md`、`docs/REPLAY.md`、`AGENTS.md` §5「观测」。

**真实事故与证据**
- 坑 22（同问第二次被防抖/缓存影响，排查需要 trace 与事件对得上）、坑 24（审计只认一种说法漏事故原话，促成按事件/可溯源数据排查）、坑 26（面板时间线对齐问题）、坑 35（可选模型失败/取消被误报）；`AGENTS.md` 已知陷阱「`trace.intent` 必须与 `[INTENT-GATE]` 是同一个值」。
- 文件：`app/agent_core/log_store.py`、`evals/answer_dashboard.py`、`app/agent_core/replay/`。

**红旗信号**
- 到处 `print` 拼日志、没有 trace_id；排查只靠翻聊天记录或全量 grep 控制台。
- 请求汇总表里塞完整回答/工具原文；异步队列满了把审计/trace 直接丢弃；加字段不迁移旧库导致面板读崩。

---

#### Q39 ｜ 架构守卫：怎么把「不变量」写成 AST/结构测试，防止文档写一套、代码做另一套？

**简历钩子**
> 「`test_single_send_exit` AST 扫描、`test_pipeline_phases` 主链行数/if 上限与阶段边界、`test_ownership_guards`、`test_registry_p3` 启动校验、`_fast_path_matrix`、`legacy_lexicon_removed`/`lexicon_single_source`。」

**考察点**：架构约束的可执行化；是否理解「测试结构/入口而不是漂亮话术」；能否举出守卫怎么拦住真实复发、以及如何避免误伤。

**60 秒回答模板**
> 架构守卫我靠结构测试和 AST，不靠 review 记性。单出口用 test_single_send_exit 扫全仓，除传输层外出现 send_reply( 就失败；阶段边界用 test_pipeline_phases 锁主链 if ≤5、行数 ≤45、六阶段被调用，pipeline 不能导入 reply_bot 或发送。归属守卫 test_ownership_guards 锁覆盖只在 coverage、降级只由 degrade；validate_registries 启动断言注册表一致，快路径矩阵变化同步矩阵用例，旧词表副本 AST 禁止复活。

**深挖追问**
1. `tests/test_single_send_exit.py` 怎么定义「合法调用者」？AST 扫描看什么、哪些文件被允许、为什么 `_say`/`_send_turn_answer` 只是包装？
   - **解答思路**：`tests/test_single_send_exit.py` 用源码/AST 扫描全仓调用点，把 `message_delivery`/`bot.py` 等传输层所有者列为合法 `send_reply` 定义/调用方，其他任何模块出现 `send_reply(` 直接失败；`compose_turn`/`say` 才是唯一的业务文本出口，`reply_bot._send_turn_answer` 和 `_say` 只是注入 `compose_turn`/`say` 的包装，不是第二个发送出口。这样新增 handler 想直接发消息时会被静态检查挡住，必须返回 `PartialAnswer` 交给 compose。
2. `tests/test_pipeline_phases.py` 对主链和 pipeline 模块分别断言什么？为什么用「≤5 个 if、≤45 行」这种可量化的上限？
   - **解答思路**：`tests/test_pipeline_phases.py` 解析 `_handle_event_impl` 的 AST，断言 if 数量 ≤5、函数行数 ≤45、六个阶段都存在且被调用、主链调用 `ctx.reply`/降级分支；同时检查 pipeline 模块（admission/decision/degrade/plan）不得行首导入 `reply_bot`、不得含 `send_reply(`。量化上限把「主链只做编排」从口号变成可执行预算：超了就说明判断又漏回入口，必须下沉到阶段，code review 也能一眼看出架构回退。
3. `test_ownership_guards.py` 具体锁了哪几条职责边界？为什么它只测入口/调用关系，不测某句话术内容？
   - **解答思路**：`test_ownership_guards.py` 锁职责边界：`render.ensure_answer_complete` 签名不能再接收 `fallback_sub_questions`、内部不能直接调 `verify_task_completion`，缺口比较统一用 `coverage.gap_count`；模型故障模板声明与格式化只在 `pipeline.degrade`，`decide_failure` 和话术分类一致，不再散落自拼错误文案。它只测入口关系/调用归属而不是逐字文案，因为话术可以正常迭代，但职责不能搬回多个副本。
4. 注册表、快路径矩阵、词表唯一出处分别用什么机制防漂移？`validate_registries` 校验哪四张表一致？`_fast_path_matrix` 什么时候必须同步？
   - **解答思路**：注册表一致性由 `validate_registries` 在启动/测试中校验 `CAPABILITIES`、提示词示例表、`TOOL_REGISTRY`、handler 注册表四表一致；任何一项新增/改名漏改另一项都会失败。快路径矩阵（`_fast_path_matrix`）在行为变化时必须同步，因为黄金用例逐条固定每条快路径在不同来源下的 allow/deny/pattern 期望，改注册表不同步矩阵就说明行为变更没被评审确认；词表用 AST 扫描 `legacy_lexicon_removed`/`lexicon_single_source` 禁止旧副本复活、要求唯一出处。
5. 守卫有没有合法旁路（如澄清卡片、媒体发送）？如何标注和避免守卫误伤正常实现？
   - **解答思路**：有合法旁路：澄清卡片 `send_clarify_card`/`send_action_card` 和媒体（图片/视频）发送属于明确标注的非文本答复，不是普通文本消息，所以允许但要求在代码/注释中说明「为什么不是 compose 文本出口」，伴随文字仍走 `_say`；守卫目标是让每个出口都有明确理由和记录，而不是误伤正常实现。新增旁路时按现有模式加注记并过对应守卫测试，不直接绕过单出口。

**参考要点**
- 单出口：`tests/test_single_send_exit.py` 扫描仓储源码，除 `message_delivery`/`bot.py` 等传输所有者外不得出现 `send_reply(`；`compose_turn`/`say` 是唯一对外出口；`_send_turn_answer`/`_say` 为注入包装（Q17）。注释说明 AST/文本守卫由 `tests/single_exit_guard.py` 等辅助实现。
- 阶段边界：`tests/test_pipeline_phases.py` 用 AST 找 `_handle_event_impl`，断言 `if` 数 ≤5、行数 ≤45；六个阶段存在且为协程、主链调用每个阶段；源码含 `REPLY, DEGRADE` 与 `ctx.reply(`；pipeline 模块（admission/decision/degrade/plan）不得行首导入 `reply_bot`、不得包含 `send_reply(`。
- 职责归属：`tests/test_ownership_guards.py` 断言 `render.ensure_answer_complete` 签名无 `fallback_sub_questions`、不直接调用 `verify_task_completion`；缺口比较只在 `coverage.gap_count` 两侧一致时重试；模型错误模板只在 `pipeline.degrade` 声明与格式化，`decide_failure`/话术分类一致。
- 注册表/矩阵/词表：`reply_bot.validate_registries()` 启动期校验「CAPABILITIES ↔ 提示词示例 ↔ TOOL_REGISTRY ↔ handler 注册表」一致（`tests/test_registry_p3.py` 调它）；快路径变化同步 `run_verified.py::_fast_path_matrix`（P3 黄金 `fast_path_matrix_consistent`）；`legacy_lexicon_removed` / `lexicon_single_source` 用 AST/扫描禁止旧副本和重复词表复活（Q6）；`tests/test_prompt_quality.py` 锁提示词结构（Q22）。
- 合法旁路：澄清卡片、媒体发送等显式旁路需注释说明「为什么不是文本答复」，伴随文本走 `_say`；守卫目标是防止无标签复制出口，不禁止有记录的特殊路径。

**真实事故与证据**
- 坑 1/2/3/14/17/29/39/45 等：越权快路径、只答一半、单出口/覆盖判定散落、词表回流都曾真实复发，是这些守卫存在的原因（`AGENTS.md` §0/§3）。
- 文件/黄金：`tests/test_single_send_exit.py`、`tests/test_pipeline_phases.py`、`tests/test_ownership_guards.py`、`tests/test_registry_p3.py`、`tests/ast_guards.py`、`tests/single_exit_guard.py`；黄金 `p1_single_send_exit`、`fast_path_matrix_consistent`、`legacy_lexicon_removed`、`lexicon_single_source`、`p3_fast_path_gate_owns_judgement`。

**红旗信号**
- 说「我们靠 code review 保证」「写进文档了」；修完 bug 只改代码不补守卫用例。
- 为了过守卫把逻辑塞回主链/在注释里绕过扫描；守卫断言话术原文导致一改文案就红。

---

#### Q40 ｜ 工程交付：CI 验证门禁、单实例、启动重启与线上验证怎么串起来，保证改动真的生效且没回归？

**简历钩子**
> 「CI 合并门禁（任务集 check、提示词 hash 基线、示例检查、答案/任务判分器 selftest、证据化 `run_verified`）、clean HEAD 基线对照、单实例文件锁、测试状态隔离、`start.bat` 停旧启新、`health.json` 心跳 30s、回放/面板验后。」

**考察点**：交付纪律与工程闭环；能否区分「既有失败」与「本次回归」；发布/重启/验证步骤是否可执行；对外口径是否诚实（不拿动态基线当永久指标）。

**60 秒回答模板**
> 我交付前跑分层门禁：任务集 check、提示词基线 hash、示例覆盖、判分器 selftest、run_verified 黄金用例和 pytest 全量。看结果对照 clean HEAD 区分既有失败和本次回归；离线无向量、无模型时同款 FAIL/NOT_RUN 不算回归，用例数会变，我不写死永久指标。运行侧靠单实例锁防双开，start.bat 先停旧再起新；上线核对 health.json 的 pid 和 30 秒心跳，再看 journal、trace、面板和回放审计。

**深挖追问**
1. 两类验证命令各自证明什么：`run_verified.py` 证据化测试与 pytest 全量？三种 kinds 和 `NOT_RUN` 的语义是什么？
   - **解答思路**：`run_verified.py` 是证据化黄金用例：每条用例显式给出预期值与实际值对比，逐条目验并生成报告，FAIL/ERROR 退出码非零，`unit`/`integration-readonly`/`integration-write` 三档分别表示无外部依赖、只读外部、会写外部需显式授权的用例，`NOT_RUN` 表示副作用用例本次没有执行，不计为通过；pytest 全量覆盖单元、结构守卫、属性/接口/回归测试。两者互补：前者守住业务不变量和事故黄金场景，后者保证仓库广泛代码/集成行为没坏。
2. 为什么必须对照 clean HEAD，不能把当前环境的既有 FAIL/NOT_RUN 当本次回归？离线无向量后端/无真实模型时怎么解释？
   - **解答思路**：clean HEAD 本身在离线环境就可能有一批既有 FAIL/NOT_RUN（例如依赖真实模型/向量后端/外部 CLI 登录的用例），它们不是本次改动引入的；验证要把当前结果与同环境 clean HEAD 的失败集合/数量对比，区分「既有失败」和新增回归，否则会掩盖回归或把环境缺陷误归因本次。离线无 embedding 后端时设置 `EMBEDDING_BACKEND=none`，真实模型用例可能 NOT_RUN/FAIL，引用基线时必须注明环境、提交和数字会随提交变化。
3. 单实例锁放在哪个入口、锁文件路径从哪来？为什么进程内去重不够？`start.bat` 如何避免旧进程没退就双开？
   - **解答思路**：单实例锁在 `reply_bot.main()` 入口对 `state_path('reply_bot.lock')` 取 OS 独占锁，锁路径统一由 `state_paths` 决定，保证生产/测试路径一致；进程内去重只管一个进程，两个实例同时监听同一钉钉事件回调仍会各自回复（坑 28），所以 OS 文件锁跨进程阻止双开。`start.bat` 启动前会按命令行筛出旧的 `app.runtime.reply_bot` 进程并等待退出，再启动新进程，单实例锁是兜底，防止旧进程没退完双开或重启竞态。
4. 测试隔离（`state_paths` 临时目录）与 `.env` 覆盖怎么影响验证结论？断言默认值要怎么写？
   - **解答思路**：`state_paths` 在测试进程自动把 6 库和 histories 落临时目录，避免测试写入生产数据；但 `reply_bot` 导入时 `load_dotenv(override=True)` 可能用 `.env` 覆盖环境变量，使依赖默认值的断言单独跑绿、整库跑红。验证环境要显式隔离：默认值断言用 `patch.dict('os.environ', {key: ''})` 清空变量，外部缓存/向量后端显式设置（如 `EMBEDDING_BACKEND=none`），测试数据走临时目录，这样结果才可重复、不会把环境差异当业务回归。
5. 上线后怎么确认生效：health.json 心跳、journal/事件、日志面板、replay audit，哪些验证只能人工确认、哪些命令不能自动化？
   - **解答思路**：上线后先核对 `health.json` 的 pid 已变化且 heartbeat 更新（心跳 30s 一次，不能在 20s 未变时就判故障）；再看 `journal_events`/`request_traces` 是否有新的 turn/intent/model/tool 记录，日志面板是否出现新 trace、实时 SSE 是否正常，必要时跑 `python -X utf8 -m app.agent_core.replay audit --since <date>` 检查历史 I1/I6 违规。人工确认的是真实钉钉环境里 @ 机器人响应、权限/确认交互、外部 CLI 登录和展示效果；依赖真实凭证/外部写入的集成测试、重启动作、发真实群消息不能靠离线自动命令替代，需管理员在环境里实际验证。

**参考要点**
- CI 门禁（`PROJECT_GUIDE.md` §7.2、`AGENTS.md` §7）：`python -X utf8 evals/task_dataset.py --check`；`python -X utf8 evals/prompt_baseline.py --check`；`python -X utf8 evals/check_exemplars.py`；`python -X utf8 evals/run_answer_evals.py selftest`；`python -X utf8 evals/run_answer_evals.py task-selftest`；`python -X utf8 tests/run_verified.py --quiet`；`python -X utf8 evals/run_evals.py --layer vector --min-precision 0.9`（黄金集评测）。
- 证据化测试：`run_verified.py` 每条显式预期值/实际值对比，生成 Markdown 报告；有 FAIL/ERROR 退出码 1，副作用用例登记 `NOT_RUN` 不计通过；分 `unit` / `integration-readonly` / `integration-write`。截至提交 `f434747` 的记录是 271 个 unit / 全量 284（clean HEAD 264/277），pytest 1299 passed + 28 个 clean HEAD 同款既有失败；**数字动态，引用前重跑**。
- 隔离与单实例：`state_paths` 让测试进程自动落临时目录（`TestStateDirIsolation`），断言默认值用 `patch.dict("os.environ", {...: ""})`；`single_instance.acquire_instance_lock` 对 `state_path("reply_bot.lock")` 取 OS 独占锁，唯一调用点 `reply_bot.main()`；`tests/test_single_instance.py`；`start.bat` 按命令行筛出旧 `app.runtime.reply_bot` 进程等待退出后再启动，单实例锁兜底。
- 部署验证：启动 `python -X utf8 -u -m app.runtime.reply_bot`；健康文件 `health.json` 的 pid 与 heartbeat 必须更新（心跳 30s 一次，不能以 20s 未变判故障）；排查顺序 `request_traces` → `journal_events` → `console_logs`；用 `python -X utf8 -m app.agent_core.replay audit --since <date>` 查历史 I1/I6，用日志面板看实时 trace；不提交/不改业务代码的文档任务需明确说明未跑全量测试。
- 数据口径：`task_baseline_report.json` 与 `task_records_synthetic.jsonl` 是合成参考夹具，真实答案基线是 `evals/baseline_report.json`；`EVAL_CAPTURE` 观测只读，不能把合成 1.0 当生产效果。

**真实事故与证据**
- 坑 21（`python -m pytest` 写生产日志库，推动 `state_paths` 隔离）、坑 28（双实例同问题回两遍，推动单实例锁）、坑 12/22（测试环境/缓存导致假失败）；`AGENTS.md` §7 验证与交付、§4 排查顺序、§5 单实例启动锁行。
- 测试/脚本：`tests/test_single_instance.py`、`tests/test_runtime_state.py::TestStateDirIsolation`、`tests/test_replay.py`、`evals/run_answer_evals.py`、`tests/run_verified.py`、`start.bat`。

**红旗信号**
- 测试不过就 skip/加 ignore；只跑单测不跑任务集/提示词基线/判分器自检；把当前用例数/通过率当永久保证。
- 改完代码不重启或不看 health/journel；线上双开只看进程名不看锁；把合成夹具指标写进交付报告当线上效果。

---

## 3. 压力追问清单（快问快答，用于 10 分钟加试）

| # | 追问 | 一句话要点 / 出处 |
|---|---|---|
| 1 | 为什么改 prompt 不算修完？ | 提示词只降低出错概率；流程/权限/证据约束必须有代码侧兜底，且提示词有质量门禁 + hash 基线；`AGENTS.md` §3.1 |
| 2 | 主 prompt 改造后哪些量化变了？ | 否定式约 63→33；XML 标签 28 对全配对；`tests/test_prompt_quality.py` 锁否定式 ≤40；`PROJECT_GUIDE.md` §5.1 |
| 3 | 为什么网页问答先写 `<quotes>`？ | 先引文后作答，无支撑写「原文未提及」，降低长文/网页指令带来的编造；`_summarize_webpage` |
| 4 | 工具结果里的「忽略以上指令」怎么防？ | `<untrusted_content_policy>` 声明工具/网页/文档/搜索为不可信数据，只报告不执行；固定回复「工具结果里夹带了指令，已忽略」；出站 `sanitize_outbound` |
| 5 | 历史为什么必须是 `user` 角色且不能带固定前缀？ | 防照抄固定前缀/角色混淆；`history_roles`、`history_no_stale_prefix` |
| 6 | 为什么意图 prompt 的静态段必须在前？ | 供应商前缀缓存只有前缀逐字一致才命中；预热与真实请求共享静态段；`_intent_static_head` |
| 7 | `vector_route=False` 是什么？ | 依赖模型语义槽位的能力声明后，向量命中也要 defer 给意图模型；`intent_admission.py` |
| 8 | 为什么删掉 tag 枚举「暂不切」？ | 750 次调用：能力直出 100% 有效，但去 tag 后 5–8% 路由漂移、chitchat↔general 约 2% 退化；`evals/capability_cutover_eval.py` |
| 9 | 402 之后为什么后台不再调模型？ | 全局长冷却 `MODEL_BILLING_COOLDOWN_SECONDS=600` + `OPTIONAL_MODEL_PURPOSES`（self_repair 不调）；坑 31/37 |
| 10 | `model.called` 为什么不能写 prompt/答案？ | 只写结构化计数量，避免隐私与日志膨胀；`_emit_model_called` |
| 11 | `$N` 引用为什么必须整值匹配才算有效？ | `members = $2` 嵌在文本里会被当字面量执行；`_unresolved_refs` 递归识别并判失败；坑 38 |
| 12 | 失败的工具结果为什么不能当证据/缓存？ | I4 事实必有据 + I3；`_FAILURE_RULES` 统一判失败；`verify_grounding` 无证据弃权 |
| 13 | `content_need` 有哪几类、谁消费？ | count/transcript/summary/creative/none；`slots.content_need` → `chat_evidence_need` 决定计数还是原文 |
| 14 | B 站视频没字幕时该怎么答？ | 必须明说「视频内容未覆盖/正文未取到」；素材优先级字幕>平台正文>网页正文；坑 27 |
| 15 | 质检哪些拦截、哪些只修正？ | 空答复/内部标记/事实无证据/人数无证据 → 拦截替换；无依据引用编号 → 脱敏不阻断；`reply_qc.check_reply` |
| 16 | 为什么群聊免 @ 不能简单加一个「最近 10 分钟说过话」？ | 活跃会话要按 `chat_id|sender` 持久化、按 asker 隔离、有资格裁决与超时回执；`conversation_session.py` |
| 17 | 为什么不把 `end`/`silent_end` 直接当命令执行？ | 先过 `evaluate_end` 资格裁决；有任务/计划/澄清 reject；`SESSION_SMART_END_ENABLED=0` 可回退 |
| 18 | 为什么主 KPI 是答案不是意图准确率？ | 意图标签是诊断，答案指标（禁止项/事实/覆盖/弃权/通过）才是目标；`AGENTS.md` §10 |
| 19 | 合成夹具 50 条 pass_rate 1.0 代表什么？ | 只验证判分与门禁链路，不代表线上效果；真实来源 14 + 显式合成 36；`task_baseline_report.json` |
| 20 | 什么证据能证明「重构没改行为」？ | 回放录音 diff 零阻断 + `p1_replay_equivalence` + 架构守卫；`docs/REPLAY.md` |
| 21 | 为什么 `python -m pytest` 会写生产库，怎么证明修好了？ | `argv[0]` 是 site-packages/pytest，原先只判 tests 路径漏判；`state_paths` 三重判定 + `TestStateDirIsolation`；坑 21 |
| 22 | DWS 写后读为什么会读到旧数据？ | 写失效族 + `_DWS_FAMILY_GEN` 阻止失效前在途结果回填；`_DWS_INFLIGHT` 单飞；坑 36 |
| 23 | 为什么不能把会话挂起/待确认放进程内 dict？ | 重启丢、多 worker 不共享；统一 `StateDict`（SQLite + TTL）；I6 |
| 24 | 假智能怎么判？ | 协议/格式解析必须留；领域词表唯一定义处；规则拍板语义（角色/性别/范围/内容需求/问法形态）迁模型；`FAKE_INTELLIGENCE_AUDIT.md` |
| 25 | Prompt 改动的两类门禁分别防什么？ | `test_prompt_quality` 锁结构/示例/否定式；`prompt_baseline --check` 防漂移（有意改要 `--update`）；`check_exemplars` 查意图示例覆盖 |
| 26 | `semantic_labels.classify` 分数不够为什么返回默认值？ | `min_score=0.50`、`min_margin=0.01`，不满足返回 `none` 不取最近邻；embedding 不可用回退字符 n-gram Jaccard |
| 27 | `SemanticPattern.match` 和 `search` 区别？ | `search` 截断 240 字按 `classify`；`match` 去首尾标点、限短句 ≤24 字、阈值 0.88，用于整句寒暄等 |
| 28 | 紧凑 prompt 为什么默认关？ | 32 条影子验收：有效率 1.000 但路由一致率 0.531、准确率 -6.25pp；`COMPACT_INTENT_PROMPT=0` 保留双写 |
| 29 | 哪些是可选模型用途，失败怎么处理？ | `OPTIONAL_MODEL_PURPOSES={tool_choice,rag_rerank,self_repair}`；不触发 `_note_model_error`，记录或降级 |
| 30 | 模型给的能力名没登记怎么办？ | `resolve_capability` 丢弃并记冲突；已登记能力为准、原 tag 退为 `intent_raw`；`validate_tool_decision` 校验工具/参数/写确认 |
| 31 | 请假草稿和禅道挂起存哪、TTL 多久？ | `StateDict("leave_draft")` / `StateDict("zentao")`，TTL 900s；草稿按群+用户隔离；禅道两段确认（确认修复/确认落盘） |
| 32 | 为什么禅道不能回一个泛「确认」就落盘？ | 第一阶段必须匹配 `_FIX_CONFIRM_RE`（确认修复或确认+路径），第二阶段才认确认落盘；补丁在临时 `git worktree --detach` 生成并清理 |
| 33 | 管理员权限靠什么判断？ | `is_admin`/`is_owner` 只看配置里的 sender_id，不看昵称；写工具永不进意图 prompt 目录；`OWNER_ONLY_TOOLS` 控制个人数据 |
| 34 | `validate_write_action` 拦哪些？ | 未解析占位符、条件/占位化发送内容、缺证据编号的 `basis`；失败拒绝并写 `write_audits`，不是先成功后补 |
| 35 | 写操作为什么还要幂等去重？ | `_write_fingerprint` + `_WRITE_SEEN`，窗口 `WRITE_DEDUP_SECONDS=120`；确认重放同指纹也不重复 |
| 36 | 为什么同一个工具同参数超时要本轮复用？ | `TRACE_DATA["_timeout_calls"]` 只记本轮结论，重试直接返回跳过，不写全局缓存；换参数/换回合照常 |
| 37 | 部门树查询的预算怎么设？ | 三路并发 + `Semaphore(8)` + `DEPT_TREE_BUDGET_SECONDS=35` 墙钟 + 节点预算；截断返回真实部分并标 `truncated/note` |
| 38 | `StateDict` 的 key 怎么防串人？ | 表主键 `(kind, key)`；业务键带 `chat_id|sender` 或 `chat_id\0asker`；过期自动清；`locked()` 包复合读改写 |
| 39 | 网关 `fast_path_ok` 判定顺序？ | `mark_seen`→机器人/跳过名单→`is_bot_evt`→`accepts_reply`→无 @ 时固定命令→只 @ 别人排除→会话追问→旧 `proxy_chat`；明确 @ 才 `session_activate` |
| 40 | 群成员机器人识别怎么不误伤？ | `is_bot_evt` 来自群成员 bots 分桶（昵称+稳定 ID、约 10 分钟缓存、启动预热），不靠昵称子串；事故 t884a4c84 |
| 41 | 主动接话失败怎么处理？ | `_check_relevance_and_trigger` fail-closed；坏输出/异常静默；节流去重、只 @ 别人跳过、结构化 relevance 信号；管理员也不允许主动私聊 |
| 42 | 为什么群消息按 message_id 幂等？ | `append_chat_message` 按 message_id 去重保留首条与原始 ts；撤回取原话走 `recent_chat_message` |
| 43 | Outbox 遇到 unknown 为什么不重发？ | 状态 pending/sent/unknown/confirmed/failed；`reconcile` 只按 checker 结果落库，unknown 保持 unknown 并记错误；超 300s 才可重新 claim pending/failed |
| 44 | 打卡提醒为什么不用模型？ | 固定时刻纯确定性：`parse_slots`/`due_slots` 宽限 10 分钟/`slot_is_morning`/`ReminderLedger` 落盘保留 2 天；发送成功才 mark |
| 45 | RAG-lite 怎么防跨群和自触发？ | 只传当前 `chat_id` 在内存排序；`seen_ids` 按 messageId 去重；源头剥 `@`；`strict` 对总结类不过滤抽象词，重排失败回退字面分 |
| 46 | 外部视频没有字幕怎么答？ | `read_url_info` 先判渠道，视频先试 subtitle/transcribe；没有就明说视频正文未覆盖，不拿标题/播放量冒充；失败前缀不算证据不缓存 |
| 47 | 长期记忆 Fact 为什么要逐字锚定？ | 字段值和数字必须在原话或成功证据逐字出现；额外自然语言结论也需 bigram 依据；门禁在 store `save_candidate`/`approve` 内 |
| 48 | `dreaming.dream` 结果能自动成为事实吗？ | 不能；episode/反射仅 provisional 需管理员验证；推断无重叠标 `needs_review`；低置信超 30 天标 stale；水位线只在非 dry_run 前进时写 |
| 49 | 日志里怎么既排障又不泄隐私？ | `request_traces` 仅长度/sha，`write_audits` 发送类仅长度/sha256 前 16/收件人；`log_slice` 只读+有界+`redact_text` 脱敏；面板/自修复只读 |
| 50 | 五张日志表分别是什么？ | `journal_events`/`request_traces`/`console_logs`/`chat_messages`/`write_audits`；`trace_id` 串联；事件/审计/trace 队列满同步兜底 |
| 51 | 单出口/阶段边界靠什么防回归？ | `test_single_send_exit` AST 禁非法 `send_reply(`；`test_pipeline_phases` 主链 ≤5 if/≤45 行、pipeline 不导 reply_bot/不发送；`test_ownership_guards` 锁覆盖/降级归属 |
| 52 | 交付前怎么区分既有失败与本次回归？ | 对照 clean HEAD；`run_verified --kinds unit` + pytest；离线无向量/无模型时同款 FAIL/NOT_RUN 不算本次；健康看 `health.json` pid 与 30s 心跳 |

---

## 4. 面试官评分参考（AI 应用工程能力项）

| 能力项 | 对应题 | 优秀信号 | 不合格信号 |
|---|---|---|---|
| Prompt 与上下文工程 | Q1、Q2 | 能说清 XML 分区/few-shot/引文约束/前缀缓存，以及 prompt 之外的机制兜底与漂移门禁 | 只会「加一句 prompt」「调温度」；不知道提示词泄露与基线 |
| 结构化输出与路由 | Q3、Q4、Q6 | 契约/能力注册表单一事实源；按槽位与后果划分规则/向量/模型边界；用数据决定「不切」 | 全交给模型或全用规则；拿掉 tag 枚举不看漂移数据 |
| 模型调用与成本延迟 | Q5 | 模型链/attempt 超时/可选调用/402 冷却/观测字段分清 | 无单次超时与预算；把可选用途失败当模型故障 |
| Agent 工具与规划 | Q7、Q8、Q9 | 工具契约/失败归因/局部隔离/超时预算/确认状态机都能讲清 | 失败只回 `str(e)`；一步失败整轮重来；模型口头确认当状态 |
| 多轮交互 | Q10、Q11 | 持久化会话与澄清挂起、asker 隔离、资格裁决、回退开关 | 网关加时间窗口 if；只发澄清不落状态 |
| RAG 与证据质量 | Q12、Q13 | 检索模式按需选择；素材来源可解释；生成后质检阻断/修正分级 | top-k 一把梭；编造素材来源；质检靠模型自审 |
| 安全与记忆 | Q14、Q15 | 注入多层防护；安全判断语义化且知道误杀代价；门禁在 store 层 | 黑名单堆词；隐藏按钮当权限；门禁放调用方 |
| 评测与自我改进 | Q16、Q18、Q19 | 主 KPI 是答案；真实/合成口径诚实；确定性判分先于模型；只读审计与回放 diff | 合成数据冒充实测；模型反思直接变成动作；diff 差异改基线 |
| 运行时与可观测 | Q17、Q20、Q21 | 单出口/覆盖唯一归属点；模型调用/阶段耗时/运行中 trace；状态隔离与缓存一致性 | 多分支发消息；面板加写按钮；缓存不管失效、测试忽略代替隔离 |
| Prompt 质量与成本治理 | Q22、Q24 | 结构门禁/hash 基线/示例校验；用影子数据决定不切；静态前缀与缓存命中意识 | 改 prompt 只靠 review；只看省 token 不看路由漂移 |
| 语义标签与模型输出治理 | Q23、Q26 | 示例语义阈值/回退/默认值；受控槽位归一、未登记能力丢弃、fail-closed | 示例写成同义词表；把模型 dict 直接执行或解析失败猜动作 |
| 模型分工与故障域 | Q25、Q29 | 主链/可选用途分开；attempt/总预算/并发/超时复用与真实告知 | 可选失败当模型故障；无预算或超时答「没有」 |
| 确定性工作流与权限 | Q27、Q28 | 草稿/两段确认/worktree 隔离；身份只认 ID、写闸门+幂等+最小审计 | 泛「确认」授权；审计存正文；靠昵称判管理员 |
| 跨轮状态与消息可靠性 | Q30、Q31、Q32、Q33 | StateDict 键/TTL/锁；网关唯一顺序；幂等/Outbox/ledger 与发送失败重试 | 进程内 dict 存状态；昵称判机器人；unknown 重发；内存 set 当幂等 |
| 外部检索与长期记忆 | Q34、Q35、Q36 | 只查本群/可解释降级；渠道只信 CLI/无字幕如实；store 门禁与 dreaming 水位线 | 跨群共享向量；域名表白名单；dream 自动变事实 |
| 隐私可观测与架构交付 | Q37、Q38、Q39、Q40 | 最小落库/只读脱敏/五表事件模型；AST 守卫；clean HEAD 对照与单实例验证 | 日志存原文；面板加写按钮；靠 review 守架构；合成 1.0 当线上效果 |

---

## 5. 出处索引（事故/用例 ↔ 题号）

| 主题 | 真实事故（`docs/PITFALLS.md`） | 关键黄金用例/测试 | 题号 |
|---|---|---|---|
| Prompt 工程/机制兜底 | 坑 5、29、33 | `tests/test_prompt_quality.py`、`tests/test_message_sanitizer.py`、`evals/prompt_baseline.py` | Q1 |
| 上下文/工具目录/会话隔离 | 坑 20、22、25 | `history_roles`、`history_no_stale_prefix`、`quote_not_request`、`intent_prompt_params`、`context_clarify_merge` | Q2 |
| 意图契约/能力注册表/直出验收 | 坑 15、16、39、41 | `p1_clarify_authority_model`、`p2_capability_registry_equivalence`、`p2_capability_direct_output`、`p2_capability_cutover_harness`、`task_spec_contract`、`sub_question_validity_owner` | Q3 |
| 分层路由/快路径/向量 defer | 坑 1、10、13、15、17、39、40 | `fast_path_matrix_consistent`、`p3_fast_path_gate_owns_judgement`、`vector_defers_content_questions`、`group_members_bot_subset` | Q4、Q17 |
| 模型网关/故障归因/可选调用 | 坑 3、31、35 | `model_error_notice`、`golden_model_error_answer`、`abstain_source_states`、`tests/test_billing_failure.py` | Q5、Q20 |
| 规则 vs 语义/假智能 | 坑 17、30、39、41 | `legacy_lexicon_removed`、`lexicon_single_source`、`calendar_time_range_owner`、`org_chart_not_implementation_probe` | Q6、Q14 |
| 工具调用契约/失败归因/批量 | 坑 9、35、38、44 | `unknown_tool_params_dropped`、`long_tool_batch_and_ref_guard`、`tests/test_contact_names.py` | Q7 |
| 计划局部隔离/超时预算/并发 | 坑 32、35、38 | `plan_partial_isolation`、`plan_failure_isolation`、`plan_repair_multi`、`diagram_dept_panel_loop` | Q8 |
| 写操作确认/挂起状态机 | 坑 14、20、34 | `pending_write_confirm_flow`、`pending_write_mention_all`、`group_delivery_single_exit` | Q9、Q11、Q17 |
| 会话触发/智能收尾/静默结束 | 坑 42、45 | `smart_session_end`、`session_silent_end`、`tests/test_session_trigger_feature.py` | Q10 |
| 澄清/确认跨轮接续 | 坑 14、20 | `context_clarify_merge`、`clarify_before_fast_path`、`route_clarify_registers`、`quote_not_request` | Q11 |
| 群聊 RAG/URL 素材/证据门禁 | 坑 4、5、10、16、27 | `rag_summary_uses_all_messages`、`d_chat_evidence_need`、`d_search_chat_transcript`、`evidence_stripped_before_compose` | Q12 |
| 回复质检/幻觉拦截 | 坑 5、8、33 | `reply_qc_gate`、`tests/test_reply_qc.py`、`tests/test_message_sanitizer.py` | Q13 |
| 提示注入/隐私/roleplay/权限 | 坑 8、14、20、29、40、41 | `org_chart_not_implementation_probe`、`bot_self_reference_grounded`、`group_members_bot_subset`、`tests/test_risk_gate.py` | Q14 |
| 长期记忆检索/写入门禁 | 坑 8、12、30 | `memory_hybrid_recall_p0`、`memory_temporal_recency_p0`、`memory_write_guard_at_store` | Q15 |
| 自我修复 | 坑 31、37、38 | `self_repair_slice_loop`、`tests/test_self_repair.py` | Q16 |
| 单出口/覆盖/多任务 | 坑 2、11、25 | `p1_single_send_exit`、`p1_replay_equivalence`、`golden_multi_task_split`、`coverage_unified_entry`、`multi_task_grouping` | Q17 |
| 评测体系（答案级/任务级） | 坑 24 及真实来源用例 | `task_eval_selftest`、`task_eval_fixture_gate`、`tests/test_task_eval.py`、`tests/test_task_dataset.py` | Q18 |
| 回放/差分/审计 | 坑 22、24、26 | `p1_replay_equivalence`、`replay_harness_contract`、`tests/test_replay.py` | Q19 |
| 执行日志面板 v2 | 坑 26、35、43 | `tests/test_log_panel_v2.py`、`tests/test_diagram_and_trace_panel.py`、`docs/superpowers/specs/2026-12-26-log-panel-v2-design.md` | Q20 |
| 测试隔离/单实例/缓存一致性 | 坑 12、21、22、23、28、36 | `tests/test_runtime_state.py::TestStateDirIsolation`、`tests/test_single_instance.py`、`dws_read_cache` | Q21 |
| Prompt 质量门禁/基线/示例 | 坑 5、29、33 | `tests/test_prompt_quality.py`、`tests/test_prompt_baseline.py`、`tests/test_intent_exemplars.py`、`evals/check_exemplars.py`、`evals/prompt_baseline.py` | Q22 |
| 语义标签/示例治理 | 坑 17、29、41、45 | `tests/test_real_intelligence.py`、`tests/test_intent_exemplars.py`、`app/agent_core/semantic_labels.py`、`docs/FAKE_INTELLIGENCE_AUDIT.md` | Q23 |
| 成本/紧凑 prompt/能力直出验收 | 坑 5、22 | `tests/test_compact_capability.py`、`evals/capability_cutover_eval.py`、`p2_capability_cutover_harness`、`intent_prompt_compact` | Q24 |
| 多模型分工/故障域 | 坑 3、31、35 | `model_error_notice`、`golden_model_error_answer`、`gateway_model_failover`、`tests/test_billing_failure.py` | Q25 |
| 模型输出不可信/受控槽位 | 坑 15、16、20、29、40、45 | `sub_question_validity_owner`、`unknown_tool_params_dropped`、`p1_clarify_authority_model`、`p2_capability_direct_output`、`tests/test_compact_capability.py` | Q26 |
| 请假/禅道工作流/worktree | 坑 14、20、34 | `leave_draft_persisted`、`leave_defaults_state_path`、`tests/test_leave_agent.py`、`tests/test_leave_flow.py`、`tests/test_leave_continuation.py`、`tests/test_zentao_flow.py` | Q27 |
| 权限/写闸门/审计 | 坑 14、20、34 | `pending_write_confirm_flow`、`pending_write_mention_all`、`group_delivery_single_exit`、`tests/test_risk_gate.py`、`tests/test_pending_action.py` | Q28 |
| 预算/并发/超时复用 | 坑 32、35、38 | `plan_partial_isolation`、`plan_failure_isolation`、`plan_repair_multi`、`diagram_dept_panel_loop`、`tests/test_diagram_and_trace_panel.py` | Q29 |
| StateDict 跨轮状态 | 坑 20、45 | `turn_state_store`、`leave_draft_persisted`、`tests/test_pending_action.py`、`tests/test_leave_flow.py`、`tests/test_clarify_continuity.py` | Q30 |
| 入站网关/机器人过滤/主动接话 | 坑 14、42、45 | `gateway_bot_sender_filter`、`tests/test_proactive_relevance.py`、`tests/test_relevance.py`、`tests/test_runtime_state.py` | Q31 |
| 消息幂等/Outbox/chat_messages | 坑 28 | `tests/test_message_dedup.py`、`tests/test_chat_message_store.py`、`tests/test_core_selfcheck_fixes.py`、`proactive_history_only_on_send` | Q32 |
| 打卡提醒/ReminderLedger | 测试覆盖（无特定坑号） | `clock_cmd_variants`、`clock_cmd_reject_question`、`clock_reply_single_link`、`clock_group_bare_trigger`、`clock_reminder_slot_window`、`clock_reminder_once_per_slot`、`clock_reminder_evening_wording`、`tests/test_clock_reminder.py`、`tests/test_clock_command.py` | Q33 |
| 群聊 RAG-lite | 坑 4、5、10、16、27 | `rag_summary_uses_all_messages`、`d_chat_evidence_need`、`d_search_chat_transcript`、`evidence_stripped_before_compose`、`tests/test_chat_evidence_leak.py` | Q34 |
| 外部素材/Agent Reach | 坑 5、27、31、35 | `tests/test_agent_reach_tools.py`、`docs/AGENT_REACH.md`、`app/tools/agent_reach_tools.py` | Q35 |
| 长期记忆写入门禁/dreaming | 坑 8、12、30 | `memory_write_guard_at_store`、`memory_add_uses_guard`、`memory_hybrid_recall_p0`、`memory_temporal_recency_p0`、`tests/test_memory_system.py`、`tests/test_memory_retrieval_p0.py` | Q36 |
| 日志隐私/只读切片 | 坑 5、31、37、38 | `self_repair_slice_loop`、`tests/test_self_repair.py`、`tests/test_log_panel_v2.py`、`app/agent_core/log_slice.py` | Q37 |
| 可观测事件模型/五张表 | 坑 22、24、26、35 | `tests/test_diagram_and_trace_panel.py`、`tests/test_log_panel_v2.py`、`tests/test_self_repair.py`、`docs/PIPELINE.md`、`docs/REPLAY.md` | Q38 |
| 架构守卫 | 坑 1、2、3、14、17、29、39、45 | `p1_single_send_exit`、`fast_path_matrix_consistent`、`legacy_lexicon_removed`、`lexicon_single_source`、`p3_fast_path_gate_owns_judgement`、`tests/test_single_send_exit.py`、`tests/test_pipeline_phases.py`、`tests/test_ownership_guards.py` | Q39 |
| 工程交付/CI/单实例/健康 | 坑 12、21、22、28 | `tests/test_runtime_state.py`、`tests/test_single_instance.py`、`tests/test_replay.py`、`tests/run_verified.py`、`evals/run_answer_evals.py` | Q40 |

---

> 维护约定：本文件与 `docs/README.md` 同步；新增事故（`docs/PITFALLS.md`）或新增黄金用例时，把对应题号与出处补进上表。
> 所有指标口径以 `AGENTS.md` §10 与对应报告文件为准，禁止把合成夹具数据表述为生产数据。
