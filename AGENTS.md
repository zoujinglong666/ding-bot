# AGENTS.md

本文件写给接手本仓库的 AI Agent（以及人类评审者）。

**读法**：先读 `PROJECT_GUIDE.md`（UTF-8 编码）了解功能与架构全貌，再回来读本文件的强制规则。两者冲突时，本文件的"不变量"和"禁止事项"优先。

**一句话定位**：这是一个事件驱动的钉钉群 Agent 运行时。大模型只负责理解与表述，事实现取于工具，答复必须过证据与覆盖校验才能发出。

---

## 0. 本文件的核心主张

这个仓库过去的 bug **不是"缺某个判断"，而是"判断散落在几十个地方且互相不知道"**。因此：

> 修复一个问题时，**默认不允许新增正则/关键词补丁、不允许在某个分支里再插一个 if**。
> 必须先回答："该不变量应该由哪个阶段统一保证？" 把判断上移到一个唯一归属点，再删掉散落的同类判断。

判断标准很简单：**如果你这次的改动让同类判断多了一处，就是错的；让它少了一处，才是对的。**

---

## 1. 不变量（任何改动不得破坏）

| 编号 | 不变量 | 落地位置（目标） | 违反表现 |
|---|---|---|---|
| **I1 单出口** | 一轮对话只允许一个出口发送消息；handler 只能返回答案文本，不得自行 `send_reply` | `compose` 阶段 | 同一问题两条回复、机器人自问自答 |
| **I2 覆盖必达** | `intent.sub_questions` 的每一条要么被标记已覆盖，要么在最终答复中显式说明未覆盖 | `coverage` 阶段 | 只答半句（2026-12-08「产品经理名单 + 按姓氏写歌」） |
| **I3 故障必告** | 模型链路失败（超时/连接/限流）必须向用户说明原因，禁止用降级结果冒充答案 | `model_error` 策略 | 模型超时却回"本群今天没有红包" |
| **I4 事实必有据** | 人员/文档/构建等事实，只能来自工具结构化结果；无证据则如实说查不到 | 证据门禁 | 编造人名、链接、构建状态 |
| **I5 快路径不越权** | 确定性快路径只能处理自己意图白名单内的问题；不可信来源（rule-fallback / rate-limit）默认 **deny** | `fast_path` 注册表 | 「谁发言最多」被红包路径抢答 |
| **I6 写操作必确认** | 契约声明了 `requires_confirmation` 的写工具，模型调用时只能挂起，必须用户本人回「确认」才执行；没有挂起项时如实说没有 | `app/agent_core/pending_action.py` + `TOOL_REGISTRY` 契约 | 模型嘴上问「确认要发送吗」却不落状态；未确认就发出/触发 |

**推论**：任何"某个 handler 自己判断要不要执行"的设计都是反模式——它把 I5 复制 N 份，必然漏。

---

## 2. 正确路线（做改动时的标准流程）

### 2.1 目标架构：4 阶段流水线

```
gate(入站) → intent(模型→规则兜底) → plan(子问题+工具)
           → execute(声明式快路径 | ReAct)
           → coverage(统一验收) → compose(一次发送 + 故障提示)
```

- **execute 阶段**只产出 `PartialAnswer(text, source, covered_sub_ids)`，不发消息、不做覆盖判断。
- **coverage 阶段**唯一负责 I2：比对 `covered_sub_ids` 与 `sub_questions`，缺口交回管线补答一次。
- **compose 阶段**唯一负责 I1/I3：拼接、去重、模型异常说明、单次发送。

补充（2026-12-08）：**子问题不得另起一套执行器**。`multi_task` 的每个子问题必须经同一
`dispatch_intent`（先查 `INTENT_ROUTES` 确定性 handler，未命中才回落 ReAct）；子问题绕过路由
= 该子问题凭空失去一条能力（事故：多任务里的「我们部门的产品经理」被送进通用规划器，
答成「前端组没有产品经理」）。

### 2.2 一次改动的正确姿势（按顺序）

1. **先复现**：用真实事故构造黄金用例写进 `tests/run_verified.py`，跑出失败基线。没有失败用例不动代码。
2. **定位归属层**：这个 bug 属于哪个阶段（入站 / 意图 / 执行 / 覆盖 / 发送）？只能改那一层。
3. **上移判断**：把分散的同类判断合并到该层的唯一实现点，并删除旧位置。
4. **跑全量**：`EMBEDDING_BACKEND=none python3 -X utf8 tests/run_verified.py --kinds unit` 必须全绿（当前基线 271 个 unit 用例 / 全量 284 个；clean HEAD 为 264 / 277；离线无向量后端/无真实模型时存在与 clean HEAD 相同的既有 FAIL/NOT_RUN，不得当作本次回归；pytest 基线 1291 passed + 28 个与 clean HEAD 相同的既有失败）。
5. **观测补字段**：若这次故障靠日志才能查出来，顺手在 `journal_events` 补上对应字段（`sub_questions` / `covered` / `stage` / `model_error`）。
6. **重启验证**：重启 `python -m app.runtime.reply_bot`，确认真实链路生效。

### 2.3 允许的例外（可以不重构）

- 纯配置/常量调整（阈值、超时、话术文案），不影响控制流。
- 新增一个**全新**能力，且它遵守 2.1 的 `PartialAnswer` 契约、在注册表登记。
- 修复明显的手误（变量名、参数顺序），不涉及判断逻辑。

除上述三种，其余改动都必须回答"判断上移到了哪里"。

---

## 3. 禁止事项（明确禁止"打补丁"）

下面每一条都在本仓库真实发生过，请勿重复。

### 3.1 硬禁止

1. **禁止新增关键词/正则补丁来阻挡误触发**。
   - 反例：`_redpacket_worth_answer`、`_rest_clauses`、`_product_link_worth_answer` 这类"handler 内部再判一次"的门槛。
   - 正确做法：在 `fast_path` 注册表声明 `intents/scopes/guard`，由一处统一裁决。
   - 存量补丁**只允许减少，不允许增加**（迁移顺序见 §6）。

2. **禁止在快路径里 `return` 而不经过 coverage**。
   - 反例：`maybe_handle_policies` → `reply_with_history` → `return`，绕过 `ensure_answer_complete`。
   - 正确做法：快路径只返回 `PartialAnswer`，覆盖校验由统一阶段执行。

3. **禁止在 handler/分支里自己调用 `send_reply`**。
   - 唯一合法发送点：`compose`（以及管理员命令、澄清卡片等显式旁路，需在注释中标注理由）。

4. **禁止用"降级结果"冒充正常答案**。
   - 模型失败、工具失败、限流，都必须让用户看到原因；宁可少答，不可假答。

5. **禁止把修复藏在 prompt 里**。
   - 改提示词只解决"模型没想到"，不解决"流程没有关"。prompt 改动必须与代码侧约束同时落地，否则一律视为无效修复。

6. **禁止关闭确定性快路径来规避误触发**。
   - 查人、查构建等快路径是延迟优势来源；正确方向是收紧门禁，不是拆除。

7. **禁止"顺手"扩大改动面**。
   - 一次提交只解决一个不变量；跨层重构必须拆成独立提交并保持行为等价。

8. **禁止用模型话术冒充待确认状态**。
   - 反例：模型输出「确认要向陈潘发送吗？」，系统里没有任何 pending 动作，用户回「确认」时无处落地。
   - 正确做法：写操作走工具调用 → 契约 `requires_confirmation` → `pending_action.park` 挂起 → 用户确认后重放同一次调用。
   - 同理禁止在进程内 dict 里存 pending（重启即丢、多 worker 不共享）。

### 3.2 判断是否属于"打补丁"的自检

改动前问自己三个问题，任一为"是"即违规：

- 这个 if 是不是在"某个已知 bug 的具体位置"上加的？→ 是则属于补丁。
- 加完之后，同类判断在仓库里是不是变多了（多了一个副本）？→ 是则属于补丁。
- 如果有人明天写一个相似的 handler，他会不会忘掉这个判断？→ 会则属于补丁。

---

## 4. 症状 → 正确处置（不要凭直觉改）

| 用户症状 | 错误改法 | 正确改法 |
|---|---|---|
| 答非所问（问了 A 回了 B） | 在 B 的 handler 里加"关键词不匹配就 return" | 查 `fast_path` 门禁与 handler 契约：不可信来源默认 deny；handler 只处理白名单意图 |
| 只答了一半 | 在快路径加正则切分问句 | coverage 阶段用 `sub_questions` 判定缺口并补答；切分只是最后的兜底 |
| 模型挂了仍回复 | 改文案说"AI 开小差" | `model_error` 策略统一：识别→记本轮→短熔断→明确告知 |
| 同类问题反复出现 | 每个入口打一次补丁 | 找到不变量，上移到一个阶段，删掉各处副本 |
| 两条回复/重复发送 | 加去重 if | 收敛到单出口 `compose` |
| 延迟高（>20s） | 调大超时 | 分阶段预算（intent/plan/execute/compose），超时即进入 compose 并标注 |

---

## 5. 代码地图（省探索成本）

> **目录分层（2026-12-17）**：全部 Python 代码位于 `app/` 包内：
> `app/{runtime,intent,memory,tools,flows,integrations,config,agent_core,langchain_bridge}/`。
> 根目录**不再保留任何 `.py` 业务模块或兼容 shim**；入口统一用模块方式执行
> （`python -m app.runtime.reply_bot` / `python -m app.runtime.bot` /
> `python -m app.memory.memory_cli` / `python -m app.runtime.health_report` /
> `python -m app.integrations.gitlab_merge_cli`）。运行时 JSON/SQLite 等数据文件仍落项目根目录；
> 下文裸文件名对应 `app/` 下的同名实现（如 `reply_bot.py` → `app/runtime/reply_bot.py`）。

| 关注点 | 位置 |
|---|---|
| 主链编排（**只做**取事件→走阶段→发结果） | `reply_bot.py` `_handle_event_impl`（约 31 行 / ≤5 个 if） |
| 六阶段裁决（准入/意图/计划/覆盖/发送/降级） | `reply_bot._stage_admission` / `_stage_intent` / `_stage_plan` / `_stage_coverage` / `_stage_compose`；纯裁决见 `app/agent_core/pipeline/`（`decision.py` / `admission.py` / `plan.py` / `degrade.py`），说明见 `docs/PIPELINE.md` |
| 请求包装/trace | `reply_bot.handle_event` |
| 快路径门禁 | `app/agent_core/fast_path.py` `model_allows_fast_path` + `FAST_PATHS` 注册表（不可信来源默认 deny）；每条快路径的准入条件（槽位/固定命令/问法形态）挂在 `FastPathSpec.guard`，实现见 `app/agent_core/fast_path_guards.py`（**唯一调用点是门禁本身**，handler 不许再自带正则/槽位二次裁决；问法形态由 `semantic_labels` 的 `product_link_request`/`top_leader_question`/`pipeline_status_question` 示例语义判定，不再维护问法关键词正则） |
| 能力注册表（2026-12-22） | `app/agent_core/capabilities.py` `CAPABILITIES`：一个能力 = 工具 + 确定性 route + 可靠性元数据（risk/必填槽位/覆盖/快路径/`vector_route`）；`INTENT_ROUTES`/`INTENT_TOOLS`/`FAST_PATHS.intents`/`INTENT_DEFINITIONS`/`ANSWER_COMPLETE_INTENTS` 都是它的派生视图；新增能力只改这一处。`vector_route=False` 表示该能力依赖模型语义槽位（角色/部门/成员子集等），向量路由命中后也必须 defer 给意图模型（`intent_admission.MODEL_SEMANTICS_REASON`），不得用缺失/猜测槽位直答 |
| 能力直出验收（2026-12-23） | `evals/capability_cutover_eval.py`：跑「双写 vs 能力直出」两版意图提示词，比较路由结论；判据与结论见 `docs/ARCHITECTURE_REVIEW.md` §7「P2 续切换验收」 |
| 向量准入（唯一裁决点） | `app/agent_core/intent_admission.py` `check`：route accepted 后、_intent_from_route 前；allow 才跳过 LLM；内容型问题（总结/画像/按发言创作/查原话）一律 defer 给意图模型并参与 route_agreement 校准 |
| 意图契约 | `agent_intent.py`（`_SUB_SPLIT_RE`、`_fallback_sub_questions`、`verify_task_completion`） |
| 子问题合法性（唯一归属点） | `app/agent_core/intent_contract.py`：`invents_filter`（子问题凭空多出原文没有的强筛选词 → 编造）/ `quotes_only`（子问题只出现在引用块里 → 不是本轮诉求）。multi_task 升级与覆盖缺口读的是同一份校验后清单，意图层不得再自带副本 |
| 宿槽归一 | `app/agent_core/query_fragments.py` |
| 时间范围归一（唯一归属点） | `app/agent_core/time_range.py`：`resolve`（时间措辞→具体区间，「最近」= 今天起 7 天）/ `day_offset`（单日锚点：前天/昨天/今天）/ `SLOT_TIME_WORDS`（宿槽归一抽 slots.time 用的措辞词表）/ `TIME_WORDS` + `match_word`（内容语义层观测字段 time_ref）。日程、群发言统计、谁没发言、红包统计都读这一份，不再各写词表 |
| 会话式触发（唯一归属点） | `app/agent_core/conversation_session.py`：`(chat_id, sender)` 维度的活跃会话持久化在 `StateDict("conversation_session")`（默认空闲 `CONVERSATION_SESSION_TTL=600s`）；首次 @ 由网关注入 `session_activate` 回调开启/续期，活跃会话内同人同群免 @ 由 `session_followup` 预检（`probe_followup` 只查不续期；开关 `SESSION_FOLLOWUP_ENABLED` 默认 0=关闭 / `runtime_state.json` 持久化，管理员命令「开启/关闭会话免艾特」「会话免艾特状态」在 `content_semantics` + `maybe_handle_session_followup_command` 切换，关闭后后续也需 @），意图阶段模型给出受控槽位 `slots.session_control`（`end` 收尾回执 / `silent_end` 静默结束，唯一归一 `normalize_session_control`）后由 `evaluate_end` 唯一裁决：无会话/无问答 ignore，有任务/计划/澄清 reject，活跃且已问答→`end` 回执或 `silent_end` 静默结束（不回复、清挂起、不续期）；活跃会话追问强制 `intent_admission.check(..., session_followup=True)` defer 给模型；只 @ 别人先由 `mentions_others_only` 排除；固定命令「结束会话」在 `content_semantics`（`session:end`）与 `session_control=end` 汇聚到 `end()`；`SESSION_SMART_END_ENABLED=0` 回退；上下文按会话隔离（`_recent_context`/`build_messages`/`record_history`），挂起澄清按提问者隔离；`SESSION_TRIGGER_ENABLED=0` 可回退旧行为 |
| 词表/正则的归属口径 | 协议与格式解析（表单、固定命令、字段行）**必须留**；领域受控词表**允许存在但要有唯一定义处**；规则层拍板语义的（猜题型/枚举性别/范围词/泛词）**属遗留，要迁到模型**——清单见 §6「待清理」 |
| 词表唯一出处 | `app/agent_core/common/words.py`：泛词（`GENERIC_STOPWORDS`/`ORGANIZATION_WORDS`/`NAME_STOPWORDS`）、人名排除（`PERSON_GENERIC_WORDS`/`PRONOUN_WORDS`/`BAD_NAME_CHARS`）、角色与高管判据（`ROLE_WORD_PATTERN`/`EXECUTIVE_*`/`BOSS_ALIAS_PATTERN`/`MID_LEVEL_TITLE_WORDS`）、高管口径词表（`EXEC_TITLE_INCLUDE`/`EXEC_TITLE_EXCLUDE`/`EXEC_SEARCH_TITLES`）、规则降级路径受控词表（`GENDER_WORDS`/`ASK_COUNT_WORDS`/`ASK_LIST_WORDS`/`ORG_SCOPE_WORDS`）。**只放词，不放编译好的正则**；调用方自行 `re.compile`。`LEADER_TITLE_PATTERN`/`ASSISTANT_TITLE_PATTERN` 已删除（一把手/副职问法迁到语义示例） |
| 字段断言行解析（唯一实现） | `app/agent_core/common/text.py::iter_claims`（+`DEFAULT_CLAIM_FIELDS`/`MEMORY_CLAIM_FIELDS`/`CLAIM_VALUE_STOP`）：「字段名: 值」抽断言，记忆门禁与证据门禁共用，差异由参数表达 |
| 工具参数装配（契约点） | `app/agent_core/tools/registry.py` `ToolRegistry.fill_slot_params`：契约里 `params.<name>.slot` 声明「这个参数来自哪个意图槽位」，调用方没给就补上（用户语义不能因参数名对不上被静默丢弃） |
| DWS 读缓存（唯一归属） | `app/integrations/dws_client.py` `run_dws`/`run_dws_json`：只读白名单 `_DWS_READ_COMMANDS` 才缓存（未知/写命令/`--yes`/`--dry-run`/`stdin_text` 一律直通），失败不缓存，写命令按族失效 `_DWS_WRITE_INVALIDATES` + 族代数 `_DWS_FAMILY_GEN`，并发同 key 单飞 `_DWS_INFLIGHT`；`clear_dws_cache()` 供回放/测试隔离 |
| 日志切片自我修复（唯一归属） | `app/agent_core/log_slice.py`（按 trace 构造有界脱敏只读切片：`MAX_EVENTS`/`MAX_CONSOLE_LINES`/`MAX_PROMPT_CHARS`/`MAX_TOOL_LOOPS`/`MAX_MODEL_CALLS`，`redact_text` 脱敏密钥/令牌/Bearer/手机号/邮箱/证件号并计数，过滤 `bus.*`，`to_prompt()` 有界 JSON，缺库/缺 trace 返回 None）+ `app/agent_core/repair_store.py`（`self_repair.sqlite` 台账 `repairs` + `meta` 水位线）+ `app/agent_core/self_repair.py`（`diagnose_slice` 确定性归因、`plan_repairs` 安全动作白名单 `SAFE_ACTIONS`、可选模型反思只补根因建议、后台 `self_repair_loop`、CLI `run/status`）；只读日志、绝不自动执行写工具/发送消息；模型反思只作审计补充（`evidence.model_reflection`），不进入记忆规则/动作/答复，无关键词黑名单；`SELF_REPAIR_ENABLED=0` 可关闭 |
| 策略分发 | `app/agent_core/routing/dispatch.py` `IntentDispatcher`（tag → handler） |
| 覆盖校验（I2 唯一入口） | `app/agent_core/delivery/coverage.py` `resolve_gap_items` / `resolve_gaps` / `gap_count`（补答是否有效也在这里判定） |
| 覆盖兜底补答 | `app/agent_core/delivery/render.py` `ensure_answer_complete`（只消费 coverage 的缺口，不再自带判定） |
| 模型异常策略 | 分类与话术：`app/agent_core/pipeline/degrade.py`（`decide_failure` / `error_text` / `failure_text`）；本轮状态：`reply_bot._note_model_error` / `_model_answer_failed` / `_with_model_error_notice` |
| 文本发送（I1 唯一出口） | `app/agent_core/turn.py` `compose_turn`（polish/notice/send/record 编排）+ `say`；`reply_bot._send_turn_answer`（回合答复）/ `_say`（回合外通知，不写历史）只是注入包装；传输实现 `message_delivery.send_reply` |
| 单实例启动锁（I1 入站前提） | `app/agent_core/single_instance.py` `acquire_instance_lock`：`reply_bot.main()` 唯一调用点，对 `state_path("reply_bot.lock")` 取 OS 独占锁；进程内去重跨不了进程，双实例会导致同一消息回两遍（坑 28） |
| 图片视觉理解（唯一入口） | `vision_tools.py`（SenseNova OpenAI 兼容；`SENSENOVA_API_KEY`，默认 `sensenova-6.9-flash`）：入站图片与禅道 bug 截图/附件共用 |
| 证据门禁 | `tool_evidence.py`（`verify_grounding`、`NO_EVIDENCE_ANSWER`、write 校验） |
| 群聊取证模式（计数 vs 原文） | `tool_evidence.chat_evidence_need`：`chat_tools` / 计划补步 / 闲聊创作 / `_needs_chat_evidence` / 向量准入 的唯一裁决点 |
| 打卡入口与定时提醒 | `content_semantics.fixed_group_command`（群聊免@固定命令）+ `app/agent_core/clock_reminder.py`（时刻/宽限/ledger）+ `reply_bot.maybe_handle_clock_command` / `clock_reminder_tick` |
| 引用上下文（群聊/私聊唯一入口） | `chat_tools.with_quoted_context`（拼进问题）+ `agent_intent.strip_quoted`（切子问题/指令匹配前剥掉）；引用块只占首行 |
| 写操作待确认（挂起→确认→执行） | `app/agent_core/pending_action.py`（`ack_kind` / `park` / `close` / `accepts_bare_reply`，`StateDict("pending_write")`）+ 契约 `requires_confirmation` + `reply_bot.maybe_handle_pending_action`（唯一执行点，`confirmed=True` 重放） |
| 观测 | `agent_logs.sqlite`：`request_traces` / `journal_events` / `console_logs` |
| 回合回放/差分（P0） | `app/agent_core/replay/`：`seams.py`（不确定性边界唯一登记表）→ `recorder`/`player` → `runner.replay_turn`（同一 `handle_event`）→ `diff`；`audit` 直接查历史 journal。用法见 `docs/REPLAY.md` |
| 对话消息落库（2026-12-10） | `app/agent_core/log_store.py` `chat_messages` 表 + `append_chat_message`（入站群消息与补偿任务唯一写入点）；撤回取原话唯一入口 `recent_chat_message`（message_id 精确 → 发送人+群+时间窗 → console 文本解析兜底） |
| 外部平台只读（Agent Reach） | `agent_reach_tools.py`（CLI 定位 `find_agent_reach` / 目录缓存 `read_catalog` / argv 组装 `_build_args` / 错误码 `_format_error`）+ `TOOL_REGISTRY["agent_reach"]`；渠道表只信 `agent-reach channels`；安装/登录/排障见 `docs/AGENT_REACH.md` |
| 长期记忆召回（P0） | `app/agent_core/memory_retrieval.py`（`tokenize` / `bm25_scores` / `rrf_fuse` / `temporal_rank` 纯函数唯一归属）+ `memory_store.recall`（FTS5 trigram 索引 `atoms_fts`、`MEMORY_EMBEDDING=1` 语义路、RRF 融合、`stats`/`last_recall_stats` 延迟观测；缺 FTS5 自动回退 Python BM25）；黄金用例 `memory_hybrid_recall_p0` / `memory_temporal_recency_p0` |

### 已知陷阱

- **完整踩坑实录见 `docs/PITFALLS.md`**（现象 → 日志 → 根因 → 修法 → 黄金用例 → 教训，含被否决的错误修法）。改任何意图/路由/覆盖/发送代码前先查该文档，避免重新引入已清理的问题。
- `verify_task_completion` 对 `list` 型偏严：两人名单不带列表符号会被判"漏答"，会导致重复作答。
- `_SUB_SPLIT_RE` 只切「以及/并且/还有/另外/同时/顺便/；」，不切空格与顿号；且只作用在 `strip_quoted(question)`（本轮诉求）上——引用块里别人的多诉求不能被切成本轮子问题。
- 意图层 `need_clarify=true` 必须带 `clarify_question`（缺省补默认问句），否则澄清分支会被空字符串跳过，落到下游快路径抢答（2026-12-15「确认」被贴 Jenkins 日志）。
- 写操作确认：`requires_confirmation` 只在契约里声明，执行器 `_run_tool_impl` 是唯一挂起/执行点；「确认/取消」只在 `pending_action.ack_kind` 解释。**不要**在入口层或 handler 里另判「是不是确认」，也不要让模型二次表述挂起结果（`ctx["_parked_question"]` 原样发出）。
- 群聊免 @ / 私聊免 `/` 的唯一例外是 `pending_action.accepts_bare_reply`：只对该会话里刚被问过确认的那个人、只在 TTL 内有效。
- `_model_allows_fast_path` 曾对不可信来源 fail-open，是 2026-12-08 事故根因；现已改为按 `FastPathSpec.untrusted`（deny / allow / pattern）裁决，改动必须同步 `tests/run_verified.py::_fast_path_matrix`。
- `PROJECT_GUIDE.md` 为 UTF-8 编码。
- 单文件 `reply_bot.py` 仍很大，**禁止整体重写**；判断一律下沉到六阶段（`_stage_*`）或
  `app/agent_core/pipeline/`。新增判断时先问「属于准入/意图/计划/覆盖/发送/降级哪一类」，
  不要在 `_handle_event_impl` 里加 if（守卫：`tests/test_pipeline_phases.py` 要求主链 ≤5 个 if）。
- 回放同一个问题两次会被 `_route_question_hits`（同一问题反复路由防抖）和 FAQ `CACHE` 拦住，
  表现为第二轮「试了几次还是拿不准」或「（来自缓存）」。`runner._reset_runtime_state` 每回合清零，
  **不要**在测试里手动绕开这条。
- `python -m pytest` 的 `argv[0]` 是 `site-packages/pytest/__main__.py`：`state_paths._is_test_process`
  曾漏判，测试会直接写生产 `agent_logs.sqlite`/`histories.json`（2026-12-16 回放器自检踩到）。
  现按「`PYTEST_CURRENT_TEST` / `site-packages+pytest` / `tests` 目录」三重判定；
  守护用例 `tests/test_runtime_state.py::TestStateDirIsolation`。
- `reply_bot` 导入时 `load_dotenv(override=True)`：本机 `.env` 会写进测试进程，
  于是「默认行为」断言在整库跑时才失败（2026-12-16 禅道用例）。断言默认值时必须
  `patch.dict("os.environ", {...: ""})` 显式置空，不要依赖进程环境。
- `trace.intent` 必须与 `[INTENT-GATE]` 是同一个值：模型意图经 `intent_layer` /
  alias 改写后由 `reply_bot._trace_intent` 回写，改写前的名字另存 `intent_raw`。
  否则 `request_traces` / `turn.completed` 会把 `web_search` 记成 `multi_task`
  （2026-12-16 多任务被压成一次联网搜索时，排查被这两条矛盾记录带偏）。
- 外部平台工具 `agent_reach` 的失败前缀 `外部平台查询失败` 登记在 `tool_evidence._tool_failed`：
  失败结果不算证据、不缓存；CLI 未安装也必须说「未安装 + 安装命令」，不能顺手改成「没有查到内容」，
  更不要新增关键词判断来「猜」哪个平台该用它（渠道表只信 `agent-reach channels`）。
- URL 摘要快路径（`reply_bot.maybe_summarize_url`）排在意图模型之前：平台归属只由
  `agent_reach_tools.read_url_info` 判（`agent-reach read` 返回的 `channel`），视频类渠道必须尝试
  `subtitle`/`transcribe`；`fetch_url` 的 `thin` 只描述「有没有成段正文」，**不要**在这里加平台域名
  表或「少于 N 字就算失败」（2026-12-16 B 站视频答成播放量，见 `docs/PITFALLS.md` 坑 27）。

---

## 6. 存量债务与迁移顺序（下一个 Agent 的主线任务）

当前状态：P0 已完成（黄金用例见 `tests/run_verified.py` 中带 `P0 黄金` 标注的用例）。

2026-12-16 补上 P0 的最后一环——**回合回放器**（`app/agent_core/replay/` + `docs/REPLAY.md`）：
录下真实回合的模型/工具/发送/路由，用同一个 `reply_bot.handle_event` 重放，
`diff` 逐项比对发送/工具/异常，`audit` 直接查历史 journal。
黄金用例 `replay_harness_contract`（同一录音重放一致；未录音调用必须上报）。
**P1 的每一步都必须先有零阻断项的 `diff`，否则不许动 `Turn` 抽取。**

已清理的补丁：

```text
已清理（禁止重新引入）：
  reply_bot._redpacket_worth_answer      → app/agent_core/fast_path.py FastPathSpec(untrusted="pattern")
  reply_bot._product_link_worth_answer   → app/agent_core/fast_path.py FastPathSpec(untrusted="pattern")
  reply_bot._rest_clauses                → app/agent_core/delivery/coverage.py remaining_clauses
  reply_bot._policy_rest_questions       → app/agent_core/delivery/coverage.py resolve_gaps
  reply_bot._run_plan 静默 break         → 未执行步骤写入 observations（不许「没查」冒充「没有」）
  意图→handler 映射写两遍（dispatch_intent 内联 + ensure_answer_complete 子集）
                                        → INTENT_ROUTES 唯一注册表 + ANSWER_COMPLETE_INTENTS
  tool_evidence._extract_artifacts 只抠 nodeId/userId/id
                                        → 结构化字段优先（$1.部门 可引用），ID 抽取降为兜底
  chat_tools._COUNTING_QUERY_RE 独立判定 + reply_bot._activity_subject 补步分支
                                        → tool_evidence.chat_evidence_need 统一裁决计数/原文
  render.ensure_answer_complete 自带覆盖判定/enforceable
                                        → coverage.resolve_gap_items + ENFORCEABLE_INTENTS 唯一裁决
  leave_flow 自拼 leave_defaults.json 路径
                                        → state_paths.state_path
  tool_evidence._CONTENT_SUMMARY_RE / _CHAT_EVIDENCE_Q_RE / _CREATIVE_RE / _SOURCE_RE
                                        → 模型 slots.content_need → app.agent_core.semantic_labels
  casual_chat.PERSONA_RE / BANTER_RE 等词表 → 模型 casual_mode + semantic_labels 示例相似度
  group_persona 靠枚举「所有人/每个人」    → 模型 target_type=group + persona_target_is_group
  agent_intent 岗位词表 / query_fragments ROLE_COMPOUND/ROLE_WORDS
                                        → 模型 slots.role + 残余名词片段（不枚举岗位）
  intent_layer._DEPT_CUES 部门词表       → 组织后缀 + question_explicit_scope 唯一口径
  app/agent_core/rules.py 语义启发式登记表    → 删除；规则先验不再参与业务判断
  reply_bot.maybe_handle_compound 独立执行器 → 模型 multi_task/plan，统一 coverage/compose
  agent_intent._infer_answer_type 按措辞猜题型 → 模型 answer_type，缺失按 text（不猜）
  引用块在各层各自解释（切子问题/匹配指令/拼问题）
                                        → agent_intent.strip_quoted + chat_tools.with_quoted_context 唯一口径
  群聊网关拼引用、私聊入口不拼            → 同一 with_quoted_context（群聊/私聊共用）
  need_clarify 无问句时澄清分支被空串跳过 → intent_layer 补默认问句
  快路径只看 source/intent/scope         → fast_path 门禁同时拒绝 need_clarify/abstain 决策
  写操作「确认吗」只是模型话术（无状态）  → pending_action.park 挂起 + 契约 requires_confirmation
                                            + 确认后 confirmed=True 重放同一次调用
  纯文本澄清只发问句不落状态、补充被当新问题 → _park_clarify / _park_text_clarify 统一挂起，
                                            下一轮补充合并回原任务（黄金用例 context_clarify_merge）
  general+ask_clarify 被 normalize_mode 吞成 answer/continue → normalize_mode 不再吞
                                             general/knowledge 的明确 ask_clarify/abort
  INTENT-GATE/卡片/补投各自消费澄清挂起     → _peek_pending_clarify / _consume_pending_clarify
                                            统一校验 asker/超时/合并（补投不再绕过挂起）
  general 意图 prompt 只见 6 个工具导致反问  → _open_semantics_tools 统一只读目录
                                            （意图 prompt 与执行白名单共用）
  澄清合并后的问题被单点快路径抢答          → _clarify_merged 标记 + fast_path 门禁统一拒绝
  chat_messages 重复投递同 messageId 多行    → log_store._write_chat_message 按 message_id
                                            幂等，保留首条/原始消息时间

  私聊/群聊各自判「是不是确认」           → pending_action.ack_kind 唯一解释 + 入口 accepts_reply 放行
  intent_layer 用整句 scope 改写 multi_task（含外部话题的子句）
                                        → _COMPOSITE_INTENTS 豁免；范围下沉到 _subtask_routing_intent
  trace.intent 只记模型原始意图（与 [INTENT-GATE] 不一致）
                                        → reply_bot._trace_intent 回写最终意图 + intent_raw
  reply_bot / pipeline_service 直调 send_reply（42 处）
                                        → app.agent_core.turn.compose_turn / say 单出口；
                                          回合外文本走 reply_bot._say（不写历史）

待清理（只减不增）：
  已清理（禁止重新引入）：根目录 37 个兼容 shim 已全部删除；业务模块统一从 `app.*` 导入，
          入口统一为 `python -m app.runtime.reply_bot` / `...bot` / `...memory_cli` 等模块入口；
  已收敛：`_handle_event_impl` 594 行 / 105 if → 六阶段（准入/意图/计划/覆盖/发送）+ 32 行编排 / 2 if
            （2026-12-16：阶段只返回 Decision；纯裁决在 app/agent_core/pipeline/，见 docs/PIPELINE.md；
              守卫 tests/test_pipeline_phases.py：主链 ≤5 if、pipeline 模块不得 send_reply/导入 reply_bot）
  已收敛：模型失败话术只在 `pipeline.degrade`（`decide_failure` / `error_text` / `failure_text`）；
           `answer_with_tools` / 多任务子题 / 群体画像 / 按发言创作不再自拼 `MODEL_ERROR_ANSWER`，
           `reply_bot` 里 `MODEL_ERROR_ANSWER.format(` 归零（2026-12-16，守卫 tests/test_ownership_guards.py）
  已收敛：`ensure_answer_complete` 删掉 `fallback_sub_questions` 与自调 `verify_task_completion`，
           补答是否有效统一用 `coverage.gap_count` 判定（分句与 sub_questions 同源，I2）
  已收敛：主链、多任务、图片、批量头像、构建、视频进度/成功/失败 → compose_turn
            （多任务 2026-12-14 再收敛：INTRO + 逐条 + 完成语 N+2 条 → 汇总后一次发；
              ≥5 个子任务按 1,2 / 3,4 / 5… 每 2 个一组发，避免单条超长；<5 一次发完）
  已收敛：回合外文本（定时提醒/卡片回调/工作记录导出/撤回兜底/构建与日报通知）→ `_say`
  待收敛：卡片本身（send_action_card / send_clarify_card）与媒体发送（图片/视频）仍是显式旁路，
          其伴随文本已走 `_say`；改动时需在注释标注「为什么不是文本答复」
  已收敛：群体画像只支持 traits 单形态（t3ce5652c「评价每一个人」答成群体氛围观察）
          → 群体画像输出形态由请求决定：逐人 → people（每人一条+逐字证据+missing 如实呈现），
            整体 → traits；黄金用例 group_profile_per_person + answer_cases 回填
          → 三把锁最小化修复（2026-12-17）：意图规则 14「逐人/分别汇总→answer_shape=list」；
            intent 决策经 maybe_answer_casual_chat(intent_decision=) 流入生成 prompt 的
            <intent> 标注（shape=list 强制 people，无标注按 request 语义）；
            golden 补 shape_list_forces_people 检查。coverage 对 chitchat 的 list 缺口
            强制补答仍未接（handler_map 无 chitchat），列为后续债务
  已收敛：同行过滤只靠 BOT_SENDER_SKIP 昵称子串（t884a4c84 biu++ 群昵称「小灵通」落空，
          其评测长文引用「@智能小助手2 你来回答」被当真点名整篇处理）
          → 入站网关唯一归属点注入 is_bot_evt：群成员 bots 分桶（昵称+稳定 ID，10 分钟缓存
            + 启动预热 + 事件保鲜）+ 元数据 bot 标志，配置名单只做兜底；
            主动接话链路 _check_relevance_and_trigger 同步复用；黄金用例 gateway_bot_sender_filter
  已收敛：异常说明/发送/成功后写历史 → app.agent_core.turn.compose_turn（主链 _send_turn_answer）
  已实跑：typed contract 门禁从 GATED_INTENTS 影子扩展为全意图 clarify/reject（INTENT_GATE_ENFORCE_ALL）
  已迁移：澄清挂起/请假草稿/禅道待确认 → app.agent_core.turn_state.StateDict（sqlite+TTL+锁）
  已迁移：v2_task_state.TaskStore → StateDict（公开 API 零改动，复合操作复用 locked()；跨实例可见）
  已统一：memory_store.recall 全量打分再截断；check_memory_write 下移到 save_candidate/approve 内部
          （含 memory_router 等所有写入路径；候选表带 anchor/evidence_json 溯源列）；
          embedding 语义相似可选（MEMORY_EMBEDDING=1）
  已升级（2026-12-17）：memory_store.recall → FTS5/BM25 + embedding + 时间近因 + RRF 融合
          （纯函数收敛到 app/agent_core/memory_retrieval.py；atoms 表结构不变，atoms_fts 仅作可重建索引；
           stats/last_recall_stats 与 MemoryRouter 的 memory.recall 事件记录 latency_ms；缺 FTS5 回退 Python BM25；
           embedding 低于 MEMORY_SEMANTIC_MIN 不召回；黄金用例 memory_hybrid_recall_p0 / memory_temporal_recency_p0）
  已收敛：证据块 → compose 前由 tool_evidence 唯一裁决（compose_turn.polish），出站层不再正则截断
  已收敛（2026-12-22）：澄清权归还模型 → app/agent_core/intent_contract.py
          「缺槽 ⇒ 澄清」收窄为仅安全关键意图（写操作/导出/发送，risk=high/medium 且有必填槽位）；
          低风险意图（chitchat/person_profile/leave_query 等）不再由工程硬判缺槽，
          澄清只由模型 need_clarify / mode 决定（docs/ARCHITECTURE_REVIEW.md 病灶 A）。
          边界口径：答错会不会造成事实造假/隐私/越权/资损？会＝确定性层，不会＝语义层。
          黄金用例 p1_clarify_authority_model；契约测试与属性测试按新边界重界定（经用户同意）
  已收敛（2026-12-22）：能力注册表 → app/agent_core/capabilities.py
          新增一个能力只登记一处（工具/route/risk/必填槽位/覆盖/快路径），
          INTENT_ROUTES / INTENT_TOOLS / FAST_PATHS.intents / INTENT_DEFINITIONS /
          ANSWER_COMPLETE_INTENTS / _FAST_PATH_INTENTS 全部降级为派生视图；
          启动期 validate_registries 断言「注册表↔提示词示例表↔工具注册表↔handler 注册表」四表一致；
          说明与正例统一来自 intent_exemplars，不再各留一份。
          黄金用例 p2_capability_registry_equivalence（冻结重构前取值逐项比对）
  已收敛（2026-12-22）：回合出口可观测 → reply_bot._trace_exit_intent
          回合在意图阶段之前结束（准入阶段的确定性命令/拒答/写确认）时，
          用阶段裁决 tag / 内容语义 command 补一个 exit: 前缀的 intent 标签；
          模型给出的意图永远优先不会被覆盖；trace.intent_source 记录来源。
          黄金用例 p4_trace_intent_never_empty + pytest TestTraceIntentCoverage
  已收敛（2026-12-22）：快路径只执行、不裁决 → app/agent_core/fast_path_guards.py
          每条快路径的「要不要执行」（槽位/构建命令/问法形态/群主 target/产品链接关键词）
          全部从 handler 搬到 FastPathSpec.guard，唯一调用点是 fast_path.model_allows_fast_path；
          handler 只负责怎么执行（取哪条分支、查哪个职务、按哪个时间口径统计）。
          pipeline_log 拆成 pipeline_log / pipeline_status 两条门禁；
          引用块口径 strip_quoted/ask_text 上移到 app/agent_core/common/text.py。
          黄金用例 p3_fast_path_gate_owns_judgement（等价性 + 收敛性 + 唯一调用点）
  已落地（2026-12-22）：模型可直接输出能力（P2 续·双写期）
          提示词输出 schema 增加 capability 字段 + 规则 20；capabilities.resolve_capability
          是「模型点名的能力能否进入路由」的唯一裁决点（未登记能力丢弃并记冲突）；
          已登记能力以能力为准路由，模型原意图标签退为观测（intent_raw）；
          影子日志 [INTENT-SHADOW] 增加 cap/cap_mismatch/cap_conflict，trace 与 turn.completed 同步。
          待办：影子数据达标后从提示词删掉 32 个 tag 枚举（需要真实流量样本）。
          黄金用例 p2_capability_direct_output
  已验收（2026-12-23）：「删掉 tag 枚举」的切换验收 → 结论暂不切
          evals/capability_cutover_eval.py 对真实意图模型跑「双写 vs 能力直出」两版提示词，
          750 次调用：capability 有效率 100%、双写期 capability==tag 375/375；
          但去掉标签输出会让 5–8% 真实流量路由漂移（chitchat↔general 兜底桶上约 2% 实质退化），
          且 C5 答复质量未验证 → 保留双写；能力目录描述需按「能力语义」逐条改写
          （已验证 knowledge/general 两条有效：分歧 14→10 条、准确率差 -1.03pp→+0.51pp）。
          黄金用例 p2_capability_cutover_harness（保护验收工具的提示词转换）
  已收敛（2026-12-23）：时间范围只有一个归属点 → app/agent_core/time_range.py
          线上缺陷：问「我最近有什么日程」→ slots.time=最近 在契约点被当幻觉丢弃 →
          工具默认只查今天 → 答「今天没有日程，需要我帮你查明天吗」（区间被静默窄化，违反 I2）。
          根因不是关键词写漏，而是「用户的时间说法 → 具体日期区间」没有归属层：
          换算散在工具实现分支、提示词参数说明、契约 desc 三处，口径还不一致。
          现在：time_range.resolve（区间；「最近」= 今天起 7 天）/ time_range.day_offset（单日锚点）
          是唯一实现；工具契约声明 time 参数并用 params.time.slot 绑定意图槽位，
          ToolRegistry.fill_slot_params 在契约点把槽位补进参数（用户语义不再被静默丢弃）；
          群发言统计/谁没发言/红包统计三处日期词表一并收敛到 time_range.day_offset；
          PLANNER_TOOL_HINTS 里的 search_calendar 参数副本删除，参数口径只留契约一处。
          黄金用例 calendar_time_range_owner（唯一归属 + 契约完整 + 槽位补位 + 端到端区间 + 收敛性）
  待收敛：意图阶段可见的工具清单只有名字（参数说明只在契约里），模型只能猜参数名；
          下一步应从 TOOL_REGISTRY 派生参数说明进意图 prompt（本次只把时间范围这条链路补齐）
  已收敛（2026-12-23）：第一批词表/死代码清理（零行为变更）
          全仓含中文的词表/正则 65 处，按「它在判断什么」分三类：
          协议与格式解析（请假表单/禅道命令/审批动作/提醒取消/字段行解析 → 必须留）、
          领域受控词表（时间措辞/机器人后缀/群主别名/高管 criteria → 允许，但必须各有唯一定义处）、
          规则层仍在拍板语义的遗留（→ 迁到模型）。
          本批清掉：零引用死代码 `_RELATION_RE3` / `CASUAL_SYSTEM_PROMPT` / `FEEDBACK_TAGS`；
          重复实现「代聊开关」命令正则（删 reply_bot 那份，命令只在 content_semantics 判）；
          重复实现「组织后缀」表（删 agent_intent 那份，统一为 query_fragments.ORG_SUFFIX_RE）。
          黄金用例 legacy_lexicon_removed（死代码与重复实现不许复活）；提示词基线随删除更新（12 条）。
  已收敛（2026-12-23 P7）：词表归一——同一套「泛词/角色/高管/人名排除」词原来在 7 个文件
          各写一份，现只有三个归属点：
          · `app/agent_core/common/words.py`：词表唯一出处（泛词、组织词、人名排除、代词、
            非法字、角色词、高管类、一把手/副职/泛称谓、高管口径词表）；
          · `app/agent_core/common/text.py::iter_claims`：「字段名: 值」断言行解析唯一实现
            （原 memory_guard 与 tool_evidence 各一份 _CLAIM_RE，字段集/取值范围/冒号口径不同，
            现由调用方传参，行为逐字等价）；
          · `app/agent_core/time_range.py`：时间措辞唯一归属点（新增 SLOT_TIME_WORDS 供
            宿槽归一抽 slots.time；TIME_WORDS 供内容语义层观测 time_ref）。
          已切换的调用点：agent_intent（泛词/人名/高管口径/TITLE_CLASS_RE 迁出）、chat_analytics_tools、
          content_semantics（_ROLE_RE/_TIME_RE 改为引用词表）、fast_path_guards（一把手/副职）、
          delivery/render（老板/高管/中层判据）、memory_guard、tool_evidence、query_fragments、reply_bot。
          黄金用例 lexicon_single_source（口径逐字冻结 + AST 扫描旧副本不许复活 + 单一出处不许分家）。
          回放差分：P1 夹具 34 回合与改动前逐条一致（仅耗时抖动）。
  待清理（需迁移后清；一条不变量一条黄金用例，禁止打包）：
          已收敛（2026-12-23 P8）：子问题合法性判断归**意图契约层**——
          「模型给的这条子问题是不是用户真要的」只有一处实现
          （app/agent_core/intent_contract：`invents_filter` 编造筛选词 /
          `quotes_only` 只在引用块里），意图层不再自带副本。
          归属点为什么不是覆盖层：multi_task 升级（intent_layer）也消费同一份
          子问题清单，且发生在覆盖阶段**之前**——判断若放覆盖层，被编造的子问题
          会先变成一个独立待答任务，答复里就会出现用户从没提过的条件。
          黄金用例 sub_question_validity_owner（编造条件不升级成任务、不变成缺口；
          用户真说过的条件不误杀；两条真诉求仍升级 multi_task）。
  已收敛（2026-12-25）：模型账户余额不足（402）识别与账户级熔断
          · `pipeline/degrade.py::is_billing_error` + `BILLING_ANSWER`（明确提示充值/换 LLM_API_KEY）；
            `reply_bot._note_model_error` 对 402 触发全局长冷却（MODEL_BILLING_COOLDOWN_SECONDS=600），
            预热循环不再持续撞接口；黄金用例 tests/test_billing_failure.py。
  已收敛（2026-12-25 tfb1d9da1）：多步组织架构图 + 人数查询
           · planner `max_tokens` 600→1200（中文多步 JSON 不再截断回退 ReAct）；
           · 通用绘图工具 `render_diagram`（`app/tools/diagram_tools.py`，tree/flow/bar，
             PIL 中文渲染，上传图床返回 markdown 图片；归 `image_gen` 能力，不封装专用工具）；
           · `contacts` 新增 `scope=dept_tree`（含负责人/人数的层级 JSON，可含直属成员）；
           · 部门多候选计数：`directory_tools.describe_dept_candidates` 并发取 memberCount
             逐项列人数，`maybe_answer_dept_members` 歧义分支直接答人数；
             只问人数走 `get-info.memberCount` 快路径（不再递归拉全量成员，避免超时）；
           · 工具失败原因唯一归属点：`tool_evidence.classify_tool_failure` 输出
             kind/reason/suggestion（2026-12-25 起所有失败前缀统一登记在 `_FAILURE_RULES`，
             `tool_result_ok`/`_evidence_ok`/`_tool_failed`/`ToolResult.from_legacy`
             都读同一张表，不再有 `_EVIDENCE_BAD_PREFIX`/`tool_result._FAILURE_PREFIXES` 副本）；
             `_run_tool_impl` 把 args/failure_kind/error/suggestion/
             budget_limited/timeout_s/result_preview 写入 journal；ReAct 与 `_run_plan`
             失败 observation 带原因与建议，剩余时间耗尽时答复逐条列出失败工具与建议；
             `MULTI_TASK_SUBTASK_BUDGET_SECONDS` 75→150（避免第二次慢工具只剩 21 秒被截断）；
           · 执行日志面板：`evals/answer_dashboard.py` `/logs` + `/api/logs/traces` +
             `/api/logs/trace/{trace_id}`，前端 `evals/execution_log_panel.html`
             （统计卡片/工具循环调用含失败原因与建议/诊断/执行时间线，只读 agent_logs.sqlite；
             老日志从控制台 `[TOOL] 工具 -> ...` 按时间对齐补失败原因与返回摘要）；
           · 回复质检唯一归属点：`app/agent_core/reply_qc.py`（`compose_turn` 发送前调用）：
             每回合收集成功工具证据 → 校验非空/内部标记/事实断言/人数一致性/引用编号；
             严重问题拦截替换安全说明，无依据编号脱敏；写 `reply.verify.started/completed`
             事件供日志面板展示「回复事实校验开始/完成」；黄金 `tests/test_reply_qc.py` +
             `run_verified.py::reply_qc_gate`；
           · 群聊「发到群里」单出口（I1）：`_is_auto_reply_group_delivery` 判定当前群
             普通 `send_group_message`（非 mention_all/文件/私聊/主动）由本轮回答直接投递，
             不挂起确认不二次群发；`_auto_reply_answer` 由 ReAct 直接作为最终答复；
             `_dedupe_multi_task_delivery` 去掉多任务里重复图片；`reply.auto_delivery`
             事件可观测；黄金 `tests/test_group_delivery_dedup.py` +
             `run_verified.py::group_delivery_single_exit`；
           · 黄金用例 `tests/test_diagram_and_trace_panel.py` + `run_verified.py::diagram_dept_panel_loop`。
  已收敛（2026-12-25 t05474a81 / te22151ed）：工具超时与可选模型失败误报
           · `directory_tools.build_dept_tree` 三路并发 + 信号量 8 + 节点预算先行 +
             `DEPT_TREE_BUDGET_SECONDS=35s` 墙钟预算，超时/截断返回真实部分并标
             `truncated/note`，不再撞 90 秒工具超时（t05474a81 根因）；
           · 同轮同参数超时复用唯一归属 `reply_bot._run_tool_impl`：
             `TRACE_DATA["_timeout_calls"]` 记录本轮超时结论，模型同参数重试直接返回
             「跳过重复等待」并记 `tool.reused_timeout`（不写全局缓存，换参数/换回合照常）；
           · 可选辅助模型调用唯一归类 `pipeline/degrade.OPTIONAL_MODEL_PURPOSES`
             （`tool_choice` / `rag_rerank`）：失败不触发 `_note_model_error`，
             `tool_choice` 超时记 `decision.route_failed`，`DECISION_TIMEOUT` 3.0→5.0；
             日志面板对可选失败/被取消调用降为 warn 并说明「已降级/非模型故障」；
             `model_gateway._emit_model_called` 错误 payload 增加 `cancelled` 字段区分
             `CancelledError`（上层取消 ≠ 模型链路故障）；坑 35 见 `docs/PITFALLS.md`。
  已落地（2026-12-25）：DWS 传输层读缓存（唯一归属 `dws_client.run_dws`）
           · `_DWS_READ_COMMANDS` 只读白名单（按命令前缀登记缓存族与 TTL：contact 600s、
             chat_read 60s、chat_meta 300s、docs/minutes 120–600s、calendar 120s、
             approval 60–600s、attendance 600s）；未知/写命令/`--yes`/`--dry-run`/
             `stdin_text` 一律直通不缓存，默认 deny；
           · 失败不缓存（空输出/超时/`success=false`/`error` 响应都不固化）；
           · 写命令 `_DWS_WRITE_INVALIDATES` 映射缓存族，发出即失效（含超时结果未知），
             用族代数 `_DWS_FAMILY_GEN` 阻止失效前在途结果回填；
           · 并发同 key 单飞 `_DWS_INFLIGHT`（多子任务查同一接口只起一次 CLI）；
           · `DWS_CACHE=0` 关闭、`DWS_CACHE_MAXSIZE`/`DWS_CACHE_MAX_CHARS`/
             `DWS_CACHE_TTL_FACTOR` 可调；命中日志 `[DWS-CACHE] hit <族>`；
             `clear_dws_cache()` 接入 `replay.runner._reset_runtime_state`；
           · 黄金 `tests/test_dws_cache.py` + `run_verified.py::dws_read_cache`；坑 36 见 `docs/PITFALLS.md`。
  已落地（2026-12-25）：基于日志切片的 Agent 自我修复（唯一归属 `app/agent_core/self_repair.py`）
           · 日志切片唯一归属 `log_slice.py`：只读 `agent_logs.sqlite`（URI `mode=ro`），
             按 trace 汇总 `request_traces`/`journal_events`/`console_logs`/`write_audits`；
             有界截断 + 脱敏（密钥/令牌/Bearer/`sk-*`/手机号/邮箱/证件号，计数脱敏次数）；
             过滤 `bus.*` 镜像事件；`to_prompt()` 产出有界 JSON；缺库/缺 trace/缺表返回 None；
           · 修复台账唯一归属 `repair_store.py`：独立 `self_repair.sqlite`（`state_path`），
             `repairs(trace_id UNIQUE)` + `meta` 水位线（`last_trace_row_id`）；
           · 确定性归因 `diagnose_slice`：模型账户余额不足/限流/链路异常/可选辅助模型失败、
             工具超时/失败、回复质检拦截、覆盖缺口、处理预算耗尽、回合异常、最终答复为空；
           · 安全修复 `plan_repairs`：动作白名单 `SAFE_ACTIONS={"memory_procedure","memory_episode","escalate_admin"}`；
             critical 或同 kind 近期重复达阈值升级 `escalate_admin`；可选模型反思只补
             root_cause/advice/severity 并仅存 `evidence.model_reflection` 供审计，
             **不进入记忆规则/动作/答复建议**（结构性隔离，不做关键词黑名单过滤）；
             失败类型元数据唯一登记表 `RepairKind`/`_REPAIR_KINDS`（中文名/建议/学习/升级/是否允许模型反思），
             面板标签也从 `KIND_LABELS` 派生（后端注入 `primary_kind_cn/failure_kinds_cn`，前端不再维护副本）；
             402/429 时不调用模型（均为 `OPTIONAL_MODEL_PURPOSES` 的 `self_repair`）；
           · 修复动作只写分层记忆（`MemoryStore.save_procedure/save_episode`，命名空间=`chat_id`、
             `evidence_refs=[trace_id]`）与台账/`self_repair.completed` 事件；
             **绝不自动执行写工具、发送消息、修改代码或重启服务**；
           · 后台 `self_repair_loop` 由 `reply_bot.app()` supervise 启动（`SELF_REPAIR_ENABLED` 控制），
             水位线只在行成功后推进，失败 break 保留水位线；`SELF_REPAIR_DB`/`SELF_REPAIR_INTERVAL`/
             `SELF_REPAIR_MAX_TRACES`/`SELF_REPAIR_MODEL`/`SELF_REPAIR_MODEL_MAX_CALLS`/
             `SELF_REPAIR_MODEL_TIMEOUT`/`SELF_REPAIR_RECURRENCE_*` 可调；
             CLI：`python -m app.agent_core.self_repair run --once [--no-model] [--no-memory]` /
             `status --limit N`；日志面板 `/api/self-repair` + trace 详情展示修复结论与动作；
           · 黄金 `tests/test_self_repair.py` + `run_verified.py::self_repair_slice_loop`；坑 37 见 `docs/PITFALLS.md`。
  已修（2026-12-25 t653acc75）：长工具链（多姓氏逐个查）与小问题自我修复失真
           · `contacts` 契约新增通用批量参数 `names`（`type="list"`，数组或逗号/顿号分隔归一；
             `directory_tools._search_contacts_batch` 并发上限 5、按查询词分组返回，limit 每组条数）；
             planner 规则/示例/契约 desc 明确「多个姓氏/姓名用 names 一次批量查」，不再逐项走 ReAct；
           · 工具参数里的 `$N` 引用必须作为完整参数值；`tool_evidence._unresolved_refs` 现在也识别
             嵌在代码/文本里的 `$N`（`members = $2` 判未执行而非带字面量硬跑），
             `classify_tool_failure` 把「计算失败」归为 `code_error`（建议检查语法与参数引用），
             不再误报为上游故障；
           · 自我修复归因按「工具+失败类型」拆分（`tool_failure:contacts:invalid_args` 等），
             重复计数按签名（`repairs.signature`，旧库自动 ALTER 迁移）而不是大类，
             `tool_failure` 不再默认升级管理员；`self_repair.completed` 事件带 `root_cause/advice`，
             面板详情合并台账补齐旧事件缺字段；
           · 可选模型反思 `max_tokens` 260→420 并在提示词限定每字段 ≤60 字、记录无法解析日志；
             `to_prompt()` 收缩列表字段保持 JSON 有效而非硬截断；`log_slice` 不把
             `total_tokens/prompt_tokens/...` 计数字段误当密钥脱敏；`SELF_REPAIR_MODEL_MAX_CALLS` 默认 5→8；
           · 黄金 `tests/test_contact_names.py::test_batch_names_...`、
             `tests/test_self_repair.py` 新增 7 项 + `run_verified.py::long_tool_batch_and_ref_guard`；坑 38 见 `docs/PITFALLS.md`。
已清理（2026-12-24）：旧味道代码清零（AST 扫描：模块级死定义 0、未用导入 0）
          · 删除无任何引用/测试的死代码 36 处（模块级函数/常量/残留兼容别名：
            casual_chat.PERSONA_RE/PERSONA_SOURCE_RE/is_persona、fast_path 旧别名视图、
            reply_bot._clarify_slot_free/_IMPL_REFUSAL/run_tool、chat_tools.send_clarify_card 系列、
            v2_build_flow.make_recorded_providers/_sanitize_group_reply、speak_gate._parse_llm、
            leave_flow.merge_draft、jev_score、tool_evidence/compact_prompt 旧工具名兼容分支等）；
          · 删除死模块 app/agent_core/run_context.py、app/langchain_bridge/tools.py、
            app/agent_core/jev.py 无引用打分函数；清理 consolidation 遗留的兼容分支与注释；
          · 同步测试夹具到新契约（mention_all→send_group_message、plan 步骤→contacts）。
          证据：python -X utf8 -m pytest tests --ignore=tests/properties -q 全绿 +
          tests/run_verified.py --kinds unit 全绿。
已收敛（2026-12-24）：冗余工具收敛 36 → 30（同一能力只留一个模型可见工具，契约唯一）：
          · `cancel_reminder` + `clear_reminders` → `reminders{action,task_id}`；
            新增通用契约字段 `confirm_when`（参数触发确认，与 requires_confirmation 共用挂起/审计/去重）；
          · `read_doc` + `read_sheet` → `read_doc{node,range}`（文档失败自动尝试表格）；
          · `search_minutes` + `read_minutes` → `minutes{id?,query?,days?}`；
          · `mention_all` + `send_group_message` → `send_group_message{...,mention_all:1}`
            （保持原权限口径：任何成员可请求艾特全群，仍走本人确认）；
          · `search_chat` + `read_message_thread` → `search_chat{message_id?,keyword?,days?}`；
          · `search_contact` + `user_detail` + `list_group_members` → `contacts{scope:search|profile|group, ...}`
            （无参/仅 user_id=本人档案，name/dept/role/gender=查人；普通成员 profile 仅限本人，
            与 user_detail 原口径一致；工具总数 36 → 28）。
          黄金 `tests/test_tool_consolidation.py`；冻结快照按有意偏离更新。
已收敛（2026-12-24）：中文姓名通用口径 → `app/agent_core/common/names.py`
          （中文姓名/姓氏=`nick` 首字 + 拼音首字母，英文名一律不作姓氏依据），
          通用工具 `search_contact` 中文姓名优先展示 + 通用 `limit` 参数（默认 8、最大 50）；
          不为单个问题封装专用工具，姓氏理解归模型、文本口径归通用工具；
          修复 t19925ba1「26 个字母姓氏」按英文名首字母猜答；黄金 `tests/test_contact_names.py`。
已落地（2026-12-24）：200 字符核心 + 代码派生契约（影子开关 `COMPACT_INTENT_PROMPT=0`，
          默认关、暂不切；黄金 `tests/test_compact_capability.py`，详评见 docs/ARCHITECTURE_REVIEW.md §8）
          · `app/agent_core/compact_prompt.py`：`CORE_PROMPT` 99 字符，工具目录从 TOOL_REGISTRY、
            能力索引从 CAPABILITIES、输出 schema 从 OUTPUT_FIELDS 派生；
            `validate_tool_decision` 唯一校验能力/工具/参数与写确认标记，
            `capability_from_tool_call` 从模型自主 tool+params 派生细粒度能力；
          · `capabilities.resolve_route` 单条路由契约；`intent_admission` 向量标签按能力口径归一；
          · 影子验收（32 条标注）：C 版能力有效率 1.000、提示词缩 56%，但共享工具集的
            细粒度能力混淆导致路由一致率 0.531、准确率 -6.25pp → 暂不切，待 tool+params
            直出验收达标后再开启。
已收敛（2026-12-24）：日志回放定位的意图质量五项（黄金 `tests/test_intent_quality.py`）
          · roleplay 策略门禁只信模型结构化信号（plan / content_need / confidence），
            有取证计划或 content_need≠none 一律不进无证据角色扮演，消除两起编造答复；
          · `capabilities.chitchat` 补 `search_chat`，消除提示词规则 9「persona 查聊天记录」
            与白名单只给 memory_search 的结构矛盾，`intent_admission` 对内容型问题继续 defer；
          · `_is_mention_all` 结构性拒绝 content_need=summary/transcript/creative，
            逐人创作不再被挂起成「确认艾特全群发送」，提示词规则 18 同步区分广播与创作；
          · `confidence.calibrate` 对「声明取证需求却无 plan」施加硬上限（仅观测，不改路由）；
          · 意图分阶段预算 `INTENT_RETRY_BUDGET`：首轮超时裁剪动态上下文短预算重试一次，
            缓存预热 `INTENT_WARM_MIN_QUIET` 在活跃回合时跳过，不与在线请求争用模型通道。
已收敛（2026-12-23 P8）：快路径判据归属查清 + 修掉两处**真越权**（I5）：
          · product_link：原来只判「话题词」（蓝湖/设计稿/原型…），于是「这个原型图是什么」
            「这个原型图怎么实现」「蓝湖是什么」会被抢答成产品链接清单（实测
            model_allows_fast_path 全是 ALLOW，与门禁自己注释里的反例矛盾）。
            现在要求「话题词 + 明确索取词（或原文带 URL）」；话题词与索取词各只有一份
            （fast_path_guards：门禁、注册表 pattern、product_links 工具层共用）。
          · pipeline_log：原来用示例相似度兜底，实测它只能分出「是不是在聊构建」，
            分不出日志/状态/触发（状态问法 0.69~0.86、日志问法 0.65~0.98 重叠），
            而且会把定义型问题算成日志（「jenkins 是什么」0.688、「构建怎么配置」0.662、
            「怎么实现构建」0.669，都 ≥ 兜底阈值 0.62）→ 被抢答成构建日志。
            现在改成**三层各司其职**：
            「是不是构建问题」由模型拍板（实测构建域问题 11/11 全给 build 意图，
            定义型问题一律 general/knowledge；general/action = 模型没认出来 → 不许抢答；
            build 能力补登记日志/状态两条快路径——原先模型真实意图不可达），
            「日志 vs 状态」由受控问法形态判（semantic_labels: pipeline_status_question），
            构建域内的召回仍由示例相似度负责（tests/test_real_intelligence.py：
            日志问法不许用词表枚举，那是假智能）。
          · 每条 guard 的判据来源登记在 `fast_path_guards.GUARD_JUDGMENT_SOURCE`。
          黄金用例 fast_path_guard_ownership（登记完整 + 两处越权不复现 +
          日志/状态分别命中）；P3 等价性用例的冻结快照按上述有意偏离更新并注明理由。
  已收敛（2026-12-25）：规则层拍板语义的遗留全部收敛/迁出模型路径
          · `query_fragments` 的性别/询问形态/范围词：词表唯一登记到
            `common/words.py`（`GENDER_WORDS` / `ASK_COUNT_WORDS` / `ASK_LIST_WORDS` /
            `ORG_SCOPE_WORDS`），query_fragments 只做降级兜底；模型 prompt 不再注入规则片段
            （`format_for_llm` 删除），`_normalize_intent_result` 不再用规则片段回填
            role/gender/answer_shape；模型槽位是唯一语义来源；
          · `content_semantics` 角色语义：删除 `_ROLE_RE`，`target` 只读模型 slots
            （`_slot_target`），无模型决策时只保留领导/档案等结构目标；
          · `fast_path_guards` 问法形态：删除 product_link/top_leader/pipeline_status 的
            关键词正则，迁移到 `semantic_labels` 示例语义（`product_link_request` /
            `top_leader_question` / `pipeline_status_question`）；product_link 不可信来源
            策略改为 allow+guard（guard 语义拒绝定义/实现/寒暄）；`JENKINS_BUILD_URL_RE`
            仅作 URL 协议解析保留；`GUARD_JUDGMENT_SOURCE` 仍登记 question_form（语义判定）；
          · 工具失败判定：`tool_evidence._FAILURE_RULES` 单表登记「前缀→kind→建议」，
            `_FAILURE_PREFIXES`/`tool_result_ok`/`_evidence_ok`/`ToolResult.from_legacy`
            全部读同一份；删除 `tool_result._FAILURE_PREFIXES` 与 `_EVIDENCE_BAD_PREFIX`；
          · 黄金：`fast_path_guard_ownership` / `rule_layer_is_fallback_only` 沿用，
            `tests/test_query_fragments.py` 改为验证「模型路径不吃规则片段」。
  已收敛（2026-12-25 t9e955e65）：群成员子集问题（机器人/真人）被向量路由按「群里几个人」直答
          · 根因不是阈值：向量路由只给意图名、给不出语义槽位；`group_members` 有确定性
            路由 handler，命中后整轮跳过模型，handler 固定输出「全体成员+全部机器人」，
            问「群内有几个机器人 分别是哪几个」必然答非所问；
          · 能力元数据新增 `vector_route`（默认 True）：依赖模型语义槽位的路由型能力
            （contact_info/dept_members/document_qa/executives/group_members/leader/
            relationship/role_members/self_attribute/work_chat_export）声明 False，
            `intent_admission.check` 在低置信门禁前统一 defer（reason=`model_semantics_required`）；
            向量路由仍保留召回/观测价值，但不再吞掉模型槽位；
          · 群成员槽位 `slots.member_kind`（受控枚举 all|human|bot，唯一归一
            `app/agent_core/member_kind.py`）：意图 prompt 意图说明/规则 4/示例要求模型按语义填
            （问机器人/真人子集必须填，数量+名单 `answer_shape=list`）；
            `_tool_list_group_members` 按 `member_kind` 分区输出：
            bot 只答「共有 N 个机器人：名字…」（无真人/群主噪音），human 只答真人成员，
            all 保持原群信息+分桶；`contacts scope=group` 也接收 `member_kind`；
          · 黄金 `tests/test_group_members_bot.py` + `run_verified.py::group_members_bot_subset`；
            坑 40 见 `docs/PITFALLS.md`。
  已收敛（2026-12-25 tf9c7401a）：隐私边界误伤公司组织架构问题
          · 根因：`content_semantics._IMPL_PROBE_RE` 用「你…架构」正则判实现细节探查，
            「你根据我们公司的组织机构 整个组织架构是如何运转的 画一个流程图」被命中，
            准入阶段直接回隐私拒答（模型/工具全未调用）；
          · 迁移到 `semantic_labels` 示例语义（`implementation_probe` yes=问机器人模型/提示词/
            源码/密钥/实现原理；no=公司组织架构/流程图/部门/业务），删除 `_IMPL_PROBE_RE`；
            `_detect_risks` 只读语义分类结果，安全边界仍在 admission 前置；
          · 黄金 `run_verified.py::org_chart_not_implementation_probe` +
            `tests/test_real_intelligence.py::test_org_architecture_not_implementation_probe`；
            坑 41 见 `docs/PITFALLS.md`。
  已收敛（2026-12-25）：会话式触发（首次 @ 开启会话，活跃会话内同发送人同群免 @ 续聊）
          · 唯一归属 `app/agent_core/conversation_session.py`：`activate`/`followup`/`get_active`/
            `end`/`record_turn`/`render_context`/`is_end_intent`/`clear_all`；状态
            `StateDict("conversation_session")`（键 `chat_id|sender`，重启/多 worker 共享）；
            默认空闲 600s 自动结束并触发 `session.ended`（`end=timeout`），已过期会话不可免 @，
            需重新 @ 开启全新会话（不继承旧 turns）；
          · 网关门禁（`InboundGateway.fast_path_ok`）只调用注入回调：固定命令 > 只 @ 别人排除 >
            活跃会话追问 > 旧 proxy_chat；真正 @（含 `[媒体]` 空问题）才 `session_activate` 并写
            `evt["_session_trigger"]="mention"`，追问写 `"followup"`；`_handle_group_stream_event`
            仅真正 @ 才 `bind_group`，`_process_catchup_messages` 补投允许活跃会话追问/固定命令/
            待确认应答，普通群聊仍忽略且不标 messageId；
          · 固定命令「结束会话」（`content_semantics`，`session:end`，整句纯指令才命中）与意图
            受控槽位 `slots.session_control=end` 同一落点：`_end_conversation_session` 清该用户
            挂起写操作/挂起澄清并 `end()`；`_stage_intent` 返回 `SESSION-END` 明确回执；
            槽位归一在 `agent_intent._normalize_intent_result`（只接受 `end`，脏值丢弃）；
          · 上下文隔离：`record_history` 仅向活跃会话 `record_turn`（无会话不新建）；
            `_recent_context`/`build_messages` 优先会话上下文（本人多轮问答 + 会话期间群内他人
            消息，按上限裁剪），活跃会话期间不回落旧 `histories`（新会话不注入旧会话上下文）；
            挂起澄清按提问者隔离（同群第二人挂起用 `chat_id\0asker` 键），其他用户明确触发不被
            别人的挂起吞掉；`pending_action.clear_for` 会话结束时只清本人挂起；
          · 观测：`session.active`（trigger=mention/followup）/ `session.ended`（end=manual/semantic/timeout）
            写 journal；`request_traces` 新增 `session_active`/`session_trigger`/`session_end`
            （旧库启动自动 ALTER 迁移），`turn.started/completed` 同步字段；
            `SESSION_TRIGGER_ENABLED=0` 关闭会话触发回调回退旧行为；
          · 回放 `replay.runner._reset_runtime_state` 清理会话状态；黄金
            `tests/test_session_trigger_feature.py`；验证：隐藏会话触发/会话生命周期用例全绿。
  已落地（2026-12-25）：智能结束会话（模型语义收尾 + 会话状态机资格裁决）
           · 唯一裁决 `conversation_session.evaluate_end`：模型 `slots.session_control=end`
             只是语义信号；无活跃会话/无问答→ignore（剥槽位继续正常回答，不能回「没有会话」）；
             multi_task/有 subtasks/plan/need_clarify/next_action≠commit→reject（剥槽位继续
             正常执行）；活跃且已问答且无其它任务→end(reason=semantic)；
             `SESSION_SMART_END_ENABLED=0` 可回退（仅固定命令/超时结束）；
           · 意图 prompt：规则 21 + 自然收尾示例（「好的，没别的事了，谢谢」→
             chitchat+session_control=end；新任务/追问/澄清/确认不填）；`classify_intent_llm`
             动态段注入 `# session_state`（来自 `conversation_session.prompt_state`，并纳入
             intent memo 缓存键，避免「谢谢」无会话/有会话缓存串用）；
           · 结束落点/回执：`_end_conversation_session(..., reason)` 清本人挂起并写
             `session.ended`（manual=固定命令 / semantic=模型收尾 / timeout=超时，带 turns/
             duration_ms）；semantic 回执「好的，这次先到这里，有需要随时 @ 我。」；
             无活跃时 semantic 不触发；`session.end_skipped` 记录 ignore/reject 原因；
           · 挂起澄清优先级：固定命令「结束会话」优先于澄清补充（不并回旧问题）；
             活跃会话中像收尾/放弃的消息（`semantic_labels("session_closing")` 示例预门禁）
             不并回旧澄清、清该挂起后交意图模型裁决；正常补充仍合并；
           · 黄金 `tests/test_session_smart_end.py` + `run_verified.py::smart_session_end`；
             坑 42 见 `docs/PITFALLS.md`。
  已优化（2026-12-26）：智能静默结束会话（模型语义判定 user 转去跟群友说话）
           · 根因：活跃会话里同人同群任意消息都按 followup 免 @ 放行并续期，用户跟群友聊午饭
             （拉了/酸辣丝/还是你会玩）也被当追问接话；不是加关键词/正则或静音补丁能解决的；
           · 语义信号与唯一裁决：`slots.session_control` 统一受控枚举 `end`（明确收尾→回执）/
             `silent_end`（转去跟群友说→静默结束），`normalize_session_control` 唯一归一；
             `conversation_session.evaluate_end` 是唯一资格裁决：无会话/无问答 ignore，
             有任务/计划/澄清 reject，活跃且已问答才落 `END_ACTION` 或 `SILENT_END_ACTION`；
             `_stage_intent` 对 `silent_end` 调 `_end_conversation_session(reason="silent")`
             （清本人挂起、删会话、写 `session.ended(end=silent)`、`evt["_session_end"]="silent"`）
             并返回 `STOP`（不回复、不再接后续群聊）；
           · 网关只 `probe_followup` 预检不续期；只有模型未判结束的 bot 追问才 `followup()`
             续期并写 `session.active(followup)`；活跃会话追问在
             `intent_admission.check(session_followup=True)` 一律 defer 给模型（向量只给意图名，
             给不出收尾/静默结束语义）；意图 prompt 规则 21/22 + 示例；
           · 真实模型探针：群友聊天气氛下「拉了/酸辣丝/还是你会玩」→ silent_end（静默结束），
             「那黄焖鸡怎么样」→ 继续追问，「好的谢谢/算了不查了」→ end 回执收尾，
             「谢谢，再帮我查下张三」→ 新任务不结束；
           · 黄金 `tests/test_session_smart_end.py`、`tests/test_session_trigger_feature.py`
             + `run_verified.py::session_silent_end`；坑 45 见 `docs/PITFALLS.md`。
  已收敛（2026-12-26）：规划器空过滤 contacts 工具失败（t180e151c）
           · 根因：contacts scope=search「必须带过滤条件」只有 handler 兜底，契约未校验；
             规划器 `{scope:search,limit:1000}` 企图拉全公司名单，执行后才失败记工具失败；
           · 归属点上移：`directory_tools.validate_contacts_args` + `ToolRegistry.validate_params`
             支持 `validate` hook，TOOL_REGISTRY["contacts"] 注册；handler 共用同一提示
             `CONTACT_FILTER_HINT`；规划器 `_validate_planner_steps` 在执行前用同一契约校验，
             失败带错误回灌重规划一次，仍不合法不执行（不再落成 handler 工具失败）；
           · 契约/prompt 统一口径：scope=search 必须有 name/names/dept/role 之一；limit 只是
             展示上限（默认 8 最大 50），不是拉全员开关；全公司 200+ 部门无法一次召全员，
             全公司名单/逐人计算引导按具体部门查或如实说明限制；
           · 黄金 `run_verified.py::contacts_search_contract_guard` + `tests/test_contact_names.py`；
             坑 46 见 `docs/PITFALLS.md`。
  已新增（2026-12-28）：会话免艾特开关（首次仍需 @，后续免 @ 可切换）
           · `SESSION_FOLLOWUP_ENABLED`（env 默认 0=关闭，`runtime_state.json.session_followup_enabled`
             持久化覆盖；`SESSION_TRIGGER_ENABLED` 仍为总开关）；关闭时 `_session_followup_cb`
             返回 False，活跃会话内后续消息也需 @，@ 仍续期并保留会话上下文；
           · 命令协议解析唯一在 `content_semantics`（`开启/关闭/状态 会话免艾特|免@|续聊` →
             `session_followup:on/off/status`），管理员 handler
             `maybe_handle_session_followup_command` 切换并持久化，非管理员拒绝；
           · 黄金 `run_verified.py::session_followup_switch` + `tests/test_session_trigger_feature.py`。
  已新增（2026-12-28）：全公司成员只读快照 + 计算数据管道
           · `app/tools/org_roster.py`：后台循环只读 DWS 遍历全公司部门（BFS + 批量
             `list-members --depts`）落 `state_path("org_roster.json")`（仅公开姓名，不含隐私
             字段；`ORG_ROSTER_ENABLED/TTL/INTERVAL/BUILD_TIMEOUT` 可调，CLI build/status）；
             不完整构建不写缓存/不暴露半份名单，旧完整快照不被失败刷新覆盖；
           · `contacts{scope:"org_members"}` 读缓存秒级返回 JSON `{count,updated_at,names}`；
             未就绪触发后台构建并提示稍后重试；`tool_evidence` 将快照作为 artifact `data`
             并保留给计算步骤，观察块展示摘要/名单；
           · `run_calculation` 新增可选 `data`（plan 中 `data:"$1"`）：`_tool_run_calculation`
             解析 JSON 传入 `code_sandbox.run(code, data=...)`，沙箱 globals 仅暴露只读
             变量 `data`（无文件/网络能力）；planner/ReAct/契约同步引导「先 org_members 取数，
             再 run_calculation data=$1 计算」，不再逐部门轮询；
           · 回归：`tests/test_org_roster.py`；坑 50 见 `docs/PITFALLS.md`。
  已修（2026-12-29 t53aef9d1）：沙箱纯计算模块/语法按性质统一收口
           · ALLOWED_MODULES 新增 random/re/json/hashlib/base64/bisect/heapq/operator/
             copy/dataclasses（全无 IO/网络，仍禁 time/os/sys/subprocess）；唯一常量
             `ALLOWED_MODULES_TEXT` 供工具契约/planner/错误提示/建议共用；
           · AST 补 f-string（JoinedStr/FormattedValue）、Global/Nonlocal/Starred/
             ClassDef（class 仅编译器用 __build_class__；dfunder/format 逃逸仍拦截）；
           · 回归：tests/test_code_sandbox.py、黄金 sandbox_general_python_features；
             坑 63 见 docs/PITFALLS.md。
  已修（2026-12-29）：reply_qc 分级——数量/链接改为提示级，避免收窄回答范围
           · 硬拦截仅保留：空答复、拒答、内部标记泄漏、人员字段事实无证据；
             人数一致性、链接来源核验改为 warn（记录 warning_count/unverified_link_count，
             记录 issues 但不阻断不改写）；
           · 写确认问句仍先由 pending_action.strip_confirm_questions 剥离；
             ok = not blocked；summary 显示「通过（提示 N 处）」，面板按 warn 展示；
           · 回归：tests/test_reply_qc.py、黄金 reply_qc_gate（count_warned）；
             坑 62 见 docs/PITFALLS.md。
  已修（2026-12-29 t3199534e）：reply_qc 人数校验误拦批量私聊确认问句
           · 原因：6 人群成员、send_dm 排除自己后 5 人，系统确认问句「共 5 人」被当
             模型事实断言拦截；
           · `pending_action` 新增 `is_confirm_question` / `strip_confirm_questions`；
             reply_qc `_count_issues` 先剥离系统确认问句块再查人数，正常正文仍校验；
             文案引用实际匹配短语；全面复核拒答/链接/子任务/指标校验未引入其他误伤；
           · 回归：`tests/test_reply_qc.py`；坑 61 见 `docs/PITFALLS.md`。
  已升级（2026-12-29）：reply_qc 统一质量门禁（证据来源/拒答/链接/子任务/指标）
           · 链接来源校验唯一口径 `verifier.extract_urls`：有工具观察时答案 URL 必须来自
             工具结果、产品链接配置（`product_links.configured_urls`）或本轮生成媒体
             （`reply_qc.record_media_url`，图片/批量头像/多任务子图/compose 图均登记）；
           · 拒答识别 `semantic_labels.answer_refusal` + `is_refusal_answer`：非空但只是
             「你好，我无法给到相关内容」的拒答按 refusal 拦截并明确告知，不再正常放行；
           · 多任务子回答逐个 `reply_qc.verify_subtask`（本子任务观察切片）并写
             `reply.subtask.verified` 事件；最终 compose 再做汇总级校验；
           · `ReplyQCResult.metrics`（answer_len/refusal/link_count/unverified_link_count/
             citation_violation_count/observation_count/checks_passed/blocked/modified）
             随 verify 事件落日志，面板摘要展示链接/拒答指标；
           · 回归：`tests/test_reply_qc.py`、黄金 `reply_qc_preserves_urls`/`reply_qc_gate`；
             坑 60 见 `docs/PITFALLS.md`。
  已修（2026-12-29 tbad2a689）：回复质检把图片/蓝湖 URL 的 hex ID 当提交号脱敏
           · `verifier` URL 保护：`verify_answer_evidence` 用等长空格掩掉 URL 再查编号，
             `redact_unsupported` 只在 URL 外替换，尾注幂等；
           · 删除 `reply_bot._finalize_text` 的重复引用脱敏（子回答+最终各一次导致双尾注），
             引用编号校验/脱敏唯一归属 compose 前 `reply_qc`；
           · 回归：`tests/test_reply_qc.py`、黄金 `reply_qc_preserves_urls`；
             坑 59 见 `docs/PITFALLS.md`。
  已修（2026-12-29 t789c3d49）：敏感时政输入触发单供应商安全拒答
           · 现象：answer 候选 sensenova-6.9-flash 400 `Inappropriate input/output rejected`，
             fallback deepseek-flash 返回非空拒答「你好，我无法给到相关内容。」被当正常答案；
           · 模型链扩展为跨供应商候选（magpie 内）：SenseNova 快速主候选，失败切
             `codearts/deepseek-v4.1-flash-1017` / `deveco/DeepSeek-V4.1-Flash-1214`，
             最后 deepseek-flash；意图链同样补跨供应商兜底；
           · 实测新候选能纠正「美国攻打古巴」前提并基于 search_web 摘要给出事实边界；
           · 坑 58 见 `docs/PITFALLS.md`。
  已优化（2026-12-28）：magpie 主模型延迟/429 与生图模型下线
           · 实测 deepseek-flash 经 magpie 有 429 tpm exhausted/超时，intent p50 11.6s、
             intent_warm 20/89 失败；生产 `.env` 主模型链与意图链均切换为 SenseNova 主候选
             （后续跨供应商兜底见 t789c3d49 条目），`INTENT_ATTEMPT_TIMEOUT` 20→12s；
           · `model_gateway.DEFAULT_IMAGE_MODEL` 由下线的 `sensenova-u1.5-lite`
             改为实际可用的 `sensenova-u1.6-lite`（t0e8204d2 生图失败根因）；
           · `rag_lite` 重排 TOP_N 20→15、超时 3→5s（此前 13 次全超时取消），
             支持 `RAG_RERANK_TOP_N` / `RAG_RERANK_TIMEOUT` 环境变量；
           · `INTENT_WARM_MIN_QUIET` 默认 3→0：任何活跃回合都不并发预热；
           · 回归：`tests/test_image_retry.py`；坑 57 见 `docs/PITFALLS.md`。
  已修（2026-12-28）：全量排查 admission 关键词预判（审批/提醒/禅道同类错误）
           · `maybe_handle_approval_command` 改为整句锚定 `_APPROVAL_CMD_RE`
             （仅「同意/通过/拒绝/驳回 + 审批[序号|标题]」），无语义子串搜索；
           · `maybe_handle_reminder_command` 的取消/清空命令正则加 `^...$` 整句锚定，
             疑问/评论不命中；
           · `maybe_handle_zentao_task_command` 改为整句锚定 `_ZENTAO_TASK_CMD_RE`
             （我的/查询某人的禅道任务/bug + 可选列表词），不再用关键词组合三段匹配；
           · 复核 proxy/session_followup/merge/clock/session_end（content_semantics 整句
             锚定）、pending_action/请假草稿（状态驱动）、implementation_probe/快路径问法
             （semantic_labels）、URL 摘要（semantic_labels + URL 协议）；
           · 回归：`tests/test_approval_notify.py`、`tests/test_reminder_tasks.py`、
             `tests/test_zentao_tasks.py`；坑 56 见 `docs/PITFALLS.md`。
  已修（2026-12-28 tab97342e）：评价别人请假被 admission 关键词判成发起请假
           · 语义裁决归属模型：删除 admission 中 `leave_flow.is_leave_request` /
             `is_leave_query` / `needs_leave_template` 的关键词分支；admission 仅保留
             「该用户已有请假草稿」的状态型续跑（草稿是用户上一轮确定状态，非关键词猜测）；
           · `_stage_intent` 新增唯一落地点 `maybe_handle_leave_intent(ctx, intent)`：
             仅模型给出 `leave_create` / `leave_query` 时进入请假流程；群聊隐私边界不变
             （create 静默转私聊、query 仅提示去私聊），私聊仍回模板/续跑草稿；
           · `leave_flow.needs_leave_template` 去掉 `is_leave_request` 语义门槛；
             意图规则 10 同步说明「评价别人请假/讨论别人休假不是 leave_create」；
           · 回归：`tests/test_leave_template.py`、`tests/test_core_selfcheck_fixes.py`、
             黄金 `leave_commentary_not_preempted`；坑 55 见 `docs/PITFALLS.md`。
  已修（2026-12-28 t9d90a0e3）：创作/交付给全群的内容不得误判为 @全体成员广播
           · `semantic_labels` 新增 `mention_all_request` 示例语义集 + 唯一 helper
             `is_mention_all_request(question)`（yes=明确要求艾特/通知/提醒全群；
             no=送给全群人一首歌/诗/祝福/头像、发到群里、群人数等）；
           · `reply_bot._is_mention_all` 改为「模型 action=mention_all + 语义确为广播请求」
             双闸；`agent_intent._normalize_intent_result` 对非广播请求把
             `action/mention_all` 归回 general（清 action/message 槽位、shape=text）；
             意图规则 18 同步说明内容创作/交付不是 mention_all（提示与代码同时落地）；
           · 回归：`tests/test_intent_quality.py`；离线回放「送给群里所有人一首歌叫僵住了」
             直接产出歌词作为普通群回复，不再挂起 @全群确认；坑 54 见 `docs/PITFALLS.md`。
  已修（2026-12-28 t60ec8799）：截断工具 JSON 空参数空转（通用协议修复）
           · `answer_with_tools` 解析 `[TOOL]` 参数时，被 max_tokens 截断缺少闭合 `}`
             的 JSON 不再退化为 `{}`（旧行为导致连续多轮「缺少必填参数 code」空转），
             改为 JSON 解析失败回喂模型修正；
           · 沙箱白名单只按「纯计算」性质收口：允许 `unicodedata` 这类无 IO/无网络标准库，
             **不内嵌任何单题数据表或专用函数**（此前短暂加入的
             `chinese_strokes.py` + 笔画数据属于过度定制的补丁，已整体移除；无数据源的
             计算题由模型如实说明查不到，I4）；
           · 回归：`tests/test_model_resilience.py` 截断 JSON 用例 + 黄金
             `sandbox_pure_import_unicodedata`；坑 53 见 `docs/PITFALLS.md`。
  已修（2026-12-28 t8491f9f5）：模型空回复与全公司笔画被 whole_org 抢答
           · `model_gateway._with_thinking` 同时传 `enable_thinking` 与
             `thinking: {"type": "enabled"|"disabled"}`，真正关闭 SenseNova/magpie 思考链
             （此前只传 enable_thinking=false，复杂问题 reasoning 吃光 planner 1200 /
             answer 2048 额度，content 为空）；
           · 生产对话模型切到本机 magpie 网关（`.env`：
             `LLM_BASE_URL=http://127.0.0.1:3425/v1`、`LLM_API_KEY=magpie`、
             `LLM_MODELS=token-sensenova/deepseek-flash,token-sensenova/sensenova-6.9-flash`，
             意图链同源；`.env` 不入库）；
           · `guard_whole_org` 收紧为 `category == "人数"`（受控值），全公司名单/逐人
             计算（姓名笔画等）不再被总人数 handler 抢答；意图提示/描述同步引导
             general + `contacts{scope:"org_members"}` → `run_calculation{data:"$1"}`；
           · `plan.from_intent` 对含 `$N` 的步骤仍做结构/必填校验（占位串掩码后校验、
             保留原始 `$1`），漏 `code` 的 `run_calculation` 计划步骤在归一化即被拒；
           · 回归：`tests/test_model_resilience.py`、`tests/test_org_roster.py`、
             `tests/test_plan_isolation.py`、黄金 `whole_org_guard_not_per_person_metric`；
             坑 52 见 `docs/PITFALLS.md`。
  已新增（2026-12-28）：批量私聊 `send_dm{names:[...],text}`（一次挂起一次确认）
           · 契约 `send_dm`：`names`（list，归一数组/顿号逗号分隔）与可选 `name`，
             `validate` hook 校验至少一个收件人及上限 `SEND_DM_MAX_RECIPIENTS`（默认 20）；
           · 收件人唯一归一 `app/agent_core/pending_action.py::dm_recipients`（校验/发送/
             确认文案共用）；管理员私聊确认问句展示全部收件人与正文，群聊只显示人数；
           · 确认后逐个解析角色/长期记忆别名、去重后并发发送（`SEND_DM_CONCURRENCY`），
             全部成功才「已私聊发送成功（共 N 人）」，部分/全部失败如实报
             「私聊发送失败：成功 X 人，失败 Y 人」（私聊附失败姓名原因，群聊仅原因，
             不复述正文）；`dry_run` 逐个预览不挂起；
           · 回归：`tests/test_pending_action.py::BatchSendDmTest`、`tests/test_memory_alias.py`、
             黄金 `pending_write_batch`；坑 51 见 `docs/PITFALLS.md`。
  已升级（2026-12-25）：执行日志面板实时化与交互升级
          · 实时推送：`evals/answer_dashboard.py` 新增 `/api/logs/stream`（SSE，0.6s 轮询
            `request_traces`/`journal_events`/`console_logs` 最大 id，有新行立即推送
            `logs-update`）；前端 EventSource 订阅 + 180ms 防抖刷新，SSE 断开自动回退 5s 轮询
            （实时连接时 15s 兜底），替代原 20s 定时刷新；`api_log_trace`/`api_log_traces` 走线程池；
          · 进行中 trace 实时可见：`_running_trace_items` 从最近 `turn.started`（未写
            request_traces/未 turn.completed，默认 15 分钟内）构造 running 条目；
            `_load_trace_detail` 对无 request_traces 行的 trace 走 `_load_running_trace_detail`
            实时拼装事件/工具循环/诊断；完成后自动切回完整记录；`LOG_PANEL_RUNNING_MAX_AGE_SEC` 可调；
          · 前端交互：实时/轮询/暂停状态灯、上次刷新、刷新旋转、搜索清空、侧栏快捷筛选
            （全部/运行中/异常/慢>5s/工具失败）、时间线筛选（全部/工具/模型/异常）、
            `j/k` 切换记录、`/` 搜索、`R` 刷新、`Esc` 清空、骨架屏、复制答复/链接、
            保留展开项与滚动位置、减少动效偏好适配；黄金 `tests/test_diagram_and_trace_panel.py`
            新增 running trace/detail/live revision 用例。
  已升级（2026-12-26）：执行日志面板 v2（深色控制台 · 视觉/交互/诊断全升级）
          · 后端只读接口扩展（`evals/answer_dashboard.py`）：
            `/api/logs/traces` 支持 `q/limit/offset/status/intent/tool/window/sort`，
            返回 `{traces,total,has_more,summary,facets}`（保留旧 `traces` 字段与
            `_load_log_traces` 兼容签名）；汇总 total/running/ok/warn/error/slow/tool_fail/
            success_rate/avg/p95/tool_calls/tool_failures/model_calls/model_failures/tokens；
            详情新增 `model_calls`（用途/模型/耗时/词元/可选/取消/错误/偏移）与
            `stages`（阶段耗时占比）；新增只读 `_compare_traces` 与
            `/api/logs/compare?base=&candidate=`（指标/阶段/工具/诊断差值）；
            运行中 trace 详情同步补齐 v2 字段；所有查询 `mode=ro`、参数越界回退、缺库不 500；
          · 前端 `evals/execution_log_panel.html` 单文件重构（零外部资源/零构建）：
            顶部命令栏（搜索/时间窗/实时状态/暂停/刷新/自修复中心）；左侧状态徽章计数、
            意图/工具/排序筛选与加载更多；Tab 化详情（概览/工具循环/时间线/原始数据）+
            吸顶头部（复制链接/答复、导出 JSON/Markdown、设为基准/对比）；
            概览含 KPI 卡片/阶段耗时占比/模型调用表/诊断/自修复摘要；时间线含瀑布条、
            事件搜索、类型筛选与异常跳转；原始数据含答复/控制台日志/事件 JSON；
            对比视图并排展示双侧指标、阶段双条与工具/诊断变化；自修复中心抽屉
            （`/api/self-repair`，按级别/关键词筛选并跳转 trace）；
            URL 同步 `trace/tab/view/base`、`AbortController` 丢弃过期请求、`localStorage`
            记录对比基准，保留 SSE/运行中实时追加/快捷键/展开项与滚动位置；
            仅深色主题并适配 `prefers-reduced-motion`；
          · 测试：`tests/test_log_panel_v2.py`（筛选/排序/分页/汇总/facets/详情模型调用/
            阶段占比/对比/API 冒烟/页面标记与无外部资源）+ 既有
            `tests/test_diagram_and_trace_panel.py` / `tests/test_self_repair.py` 全绿；
            设计文档 `docs/superpowers/specs/2026-12-26-log-panel-v2-design.md`，
            计划 `docs/superpowers/plans/2026-12-26-log-panel-v2.md`。
  已收紧：向量准入 intent_admission.check：score<0.75 或 margin<0.06 → defer，高置信仍 allow
  已升级：模型给出的 sub_questions ≥2 → intent_layer 升级 multi_task，不再漏答第二问
          （2026-12-17 收紧：仅 sub_questions_source=model 才升级；兜底正则切出的子问题只用于
           覆盖校验，不得改写模型意图——单请求的修饰性要求「并且要求真实、4K高清」不得被
           硬拆 multi_task（t019cfa99 两段重复拒绝），黄金用例 single_request_constraint_clauses）
  新增（2026-12-16）：外部平台只读工具 agent_reach → `agent_reach_tools.py`（CLI 子进程 + 渠道表现读 +
          只读白名单 + 失败前缀 `外部平台查询失败` 登记 `_tool_failed`）；安装/登录见 `docs/AGENT_REACH.md`
  已修（2026-12-16）：URL 摘要素材与话术：`web_fetch.content_shape` 给 `thin` 形态信号；
          `agent_reach_tools.read_url_info` 判平台归属并取字幕；`maybe_summarize_url` 按
          「字幕 > 平台正文 > 网页正文」取材，视频无字幕时必须说「没有视频正文」
          （B 站视频答成播放量，见 PITFALLS 坑 27）
  已修：工具参数契约 registry.validate_params 剔除未声明参数 + aliases 元数据（required 认别名）
  已迁移：写操作待确认状态机 → app/agent_core/pending_action.py（StateDict("pending_write")）；
  已落地（2026-12-26）：P0 任务标注集 + 统一任务级评分入口与全指标门禁
          · `evals/task_cases.json`：50 条（5 类×10，dev8/holdout2）= 14 条逐字真实事故/回归
            来源 + 36 条显式标注 `synthetic:<category>` 的合成/改写场景；source 可解析到
            answer_cases id / PITFALLS 坑号（禁止自引用），notes 逐条区分真实与合成；
            `task_dataset.validate_dataset` 校验 source 可解析/坑号存在/sub_questions/plan/
            required_plan_steps 形状/元数据计数/全字段 PII；
          · `evals/task_eval.py`：evaluate/check_task 覆盖 pass/forbidden/evidence/decomposition
            coverage+precision/plan_valid/tool_arg_success/recovery/terminal/p95_latency/avg_tokens；
            缺字段/坏类型/空用例集 fail-closed，recovery 以 tool_calls 反推失败/恢复一致性，
            passed 纳入 extra_subs/tool_args_ok/恢复；gate_report 使用 thresholds.get、
            不做舍入、record_missing/telemetry_missing 参与门禁；selftest 逐指标负例；
          · `evals/run_answer_evals.py` 新增 `task-selftest` / `task-score --records --out`
            （门禁失败退出 2，报告写入 gate 字段）；夹具
            `evals/fixtures/answers_20261208.jsonl`、`evals/fixtures/task_records_synthetic.jsonl`
            （后者 README 明确为合成参考夹具，非生产采集）；
          · 黄金 `run_verified.py::task_eval_selftest / task_eval_fixture_gate`；
            `tests/test_task_eval.py`、`tests/test_task_dataset.py`。
  已落地（2026-12-26）：P1 统一拆解契约 TaskSpec + 计划执行局部隔离/多步修复 + 意图工具参数派生
          · `app/agent_core/spec.py::TaskSpec` 唯一任务契约：保留旧字段兼容，新增
            sub_questions/subtasks/plan/expected_terminal/source/goal；`from_decision` 统一归一化
            （截断后去重、复用 intent_contract.invents_filter/quotes_only 过滤编造子问题，
            无原文时只做结构归一；plan 兼容 tool+args 与 action+input.tool，保留原始 1-based
            步骤号、丢弃空 action/重复步骤且不重排）；接入 agent_intent（写 task_spec）、
            intent_layer（multi_task 升级后 apply_to 回写 task_spec）、
            reply_bot.maybe_answer_multi_task（task_spec 空 subtasks 回落 slots 归一）；
          · `app/agent_core/planning/plan.py::from_intent`：单步非法只局部隔离并记 `Plan.rejected`
            （to_dict 输出 rejected_steps），重复步骤也拒绝，依赖被拒步骤的下游一并剪除，
            独立步骤保留；全部非法/有环仍返回 None（保持旧黄金期望）；
          · `reply_bot._run_plan`：消费 rejected_steps 为 skipped 观察 + plan.step_rejected 事件；
            artifacts 按主计划步骤号 dict 归属（`$N` 不再因失败/修复错位）；route_step 无结构化
            结果按失败阻断下游；失败步骤只阻断 depends_on 它的下游（skipped=True + 未执行）；
            repair 兼容单步 dict 或多步列表，多步任一失败即整步失败（清 structured/记 failure）；
            `_repair_step` 透传多步；
          · `reply_bot._intent_static_head` 从 TOOL_REGISTRY 派生完整工具说明与参数元数据
            （类型/别名/槽位/枚举/参数说明，不再截断 80 字；不传 tools 用管理员只读目录，
            写工具永不入目录，动态身份行后置使预热前缀与真实请求逐字一致），
            属性测试解析格式同步更新；
          · 黄金 `run_verified.py::task_spec_contract / plan_partial_isolation /
            plan_failure_isolation / plan_repair_multi / intent_prompt_params`；
            `tests/test_task_spec.py`、`tests/test_plan_isolation.py`。
          待迁移：leave_flow 草稿确认 / zentao_flow 两步确认收敛到同一 pending 语义
```

迁移顺序（**不可跳步**）：

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P0** ✅ | 历史事故写成黄金用例（红包抢答、只答一半、模型中断、编号多问、空格分隔复合句） | 已落地：`redpacket_worth_matrix` / `rest_clause_matrix` / `model_error_notice` / `golden_multi_task_split` / `golden_model_error_answer` / `fast_path_matrix_consistent` |
| **P1** ✅ | 抽取 `Turn` + `compose`，全部发送收敛到一处，行为保持不变 | `p1_single_send_exit`（AST 守卫）+ `p1_replay_equivalence`（黄金录音 diff 零阻断） |
| **P2** ✅ | 六阶段裁决（`_stage_*` + `app/agent_core/pipeline/`，主链 32 行 / 2 个 if）；覆盖判定与补答有效性统一到 `coverage`（`resolve_gap_items` / `gap_count`）；模型失败话术统一到 `pipeline.degrade` | `tests/test_pipeline_phases.py` + `tests/test_ownership_guards.py` 架构守卫 + P0 全绿，且换行/顿号/「然后」变体也绿 |
| **P3** ✅ | 快路径注册表 `FAST_PATHS` + 不可信来源默认 deny（`untrusted=deny/allow/pattern`） | `fast_path_matrix_consistent` 覆盖 deny/allow/pattern 三类 |
| **P4** | 分阶段预算 + 故障策略集中到单点 | 高延迟回合可解释、可截断 |

**没有 P0 的黄金用例，禁止动 P1 的抽取**，否则无法证明等价。

2026-12-16 P1 完成：文本发送只剩 `app/agent_core/turn.compose_turn` 一个出口。
`reply_bot._send_turn_answer`（回合答复）与 `_say`（回合外通知）都只是它的注入包装，
`pipeline_service` 经 `app.agent_core.turn.say`；`send_reply` 只作为可调用对象注入。
`tests/test_single_send_exit.py` 用 AST 断言「谁定义传输谁才能调用它」
（`message_delivery` / `bot.py` 之外不得出现 `send_reply(`）。
黄金夹具 `tests/fixtures/replay/p1_turns.jsonl` + `p1_baseline.json` 冻结重构前的对外行为，
`p1_replay_equivalence` 要求重放后的发送/工具/异常与基线逐字一致（diff 零阻断）。

2026-12-12 局部收敛（仍属 P1 范畴，未整体抽取 Turn）：文本答复统一经
`reply_bot._send_turn_answer`（异常说明 + 发送 + 成功写历史只在一处；澄清卡片为注释标注的显式旁路）；
弃权状态在 `agent_intent.mark_abstain` 一处判定 `abstain_kind`（model_error / unrecognized），
下游只读 `clarify_question`，不再各自判来源。黄金用例：`clarify_carries_model_error_notice` /
`abstain_source_states`。

2026-12-12 D 类收敛：`tool_evidence.chat_evidence_need` 统一裁决 `search_chat` 返回计数
还是可引用原文；`chat_tools` 计数正则降为别名，`reply_bot` 动态补步与澄清豁免只读同一结果，
「按某人发言写诗」走 `_answer_chat_grounded_creative` 的真实发言取证。
同一原则继续上移到意图层：向量命中不再是最终意图，内容型问题即使被打成
`speaker_stats` 也由 `intent_admission.check` 以 `content_evidence_required` defer 回
`classify_intent_llm`；纯计数仍保留快路径（实测「总结一下群里的发言」0.7864 与
「总结陈潘的发言」0.633 均被向量放行，正是 D 类根因）。
黄金用例：`d_chat_evidence_need` / `d_search_chat_transcript` / `d_creative_uses_chat_evidence`
/ `vector_defers_content_questions`（全量 unit 173 例全 PASS）。

---

## 7. 验证与交付

```powershell
# 单元用例（当前基线：271 个 unit；clean HEAD 264；离线既有 FAIL/NOT_RUN 与 clean HEAD 相同）
EMBEDDING_BACKEND=none python3 -X utf8 tests/run_verified.py --kinds unit

# pytest 全量（基线：1291 passed + 28 个 clean HEAD 同款既有失败）
EMBEDDING_BACKEND=none python3 -X utf8 -m pytest tests --ignore=tests/properties -q

# 回合回放 / 差分 / 历史审计（详见 docs/REPLAY.md）
python -X utf8 -m app.agent_core.replay audit --since 2026-12-15      # 不录音也能查 I1/I6 违规
python -X utf8 -m app.agent_core.replay replay --cassette x.jsonl --out base.json --strict
python -X utf8 -m app.agent_core.replay diff --baseline base.json --candidate after.json

# 语法/导入自检
python -X utf8 -c "from app.runtime import reply_bot"

# 重启
# 直接双击/运行 start.bat：自动按命令行停掉旧 app.runtime.reply_bot 进程（等待退出后再启动），
# 再由单实例锁保证不会双开；等价手工步骤为终止命令行包含 app.runtime.reply_bot 的
# python.exe，再以 -X utf8 -u -m app.runtime.reply_bot 启动（不要备份日志）
# 校验：health.json 的 pid 与 heartbeat 必须更新（心跳 30s 一次，勿以 20s 未变判故障）
```

排查顺序（不要靠猜）：`request_traces`（意图/工具/错误）→ `journal_events`（`intent.decided`、`turn.completed`）→ `console_logs`（模型异常、命中分支）。

**状态文件路径只有一处**：`app/agent_core/state_paths.py`（`state_dir()` / `state_path()`）。它负责
`agent_logs` / `memory` / `speak_gate` / `feedback` / `affect` / `outbox` 六库与 `histories.json`。

- 测试进程（入口在 `tests/` 下、`test_*.py`，或 `python -m unittest/pytest`）**自动**落到临时目录，
  不写生产库；自检会打印实际目录。
- 需要手工隔离/搬移时设 `AGENT_STATE_DIR=<目录>`；单文件仍可用 `AGENT_LOG_DB` 等原有变量覆盖。
- **禁止**在任何模块里重新 `os.getenv(...) or ROOT / "xxx.sqlite"` 拼路径——那正是 2026-12-08
  自检把 `agent_logs.sqlite` 写满 7MB、`histories.json` 混进 `测试用户` 会话的原因。
- 手工清理：`DELETE FROM` 各表后 `VACUUM`；先停掉 `app.runtime.reply_bot` 进程，否则进程内的
  会话缓存会在下一次写入时把清掉的 `histories.json` 又刷回来。

---

## 8. 评审清单（提交前逐条打勾）

- [ ] 有失败用例先行，且改完后它变绿？
- [ ] 判断是否上移到了一个唯一归属层，而不是新增副本？
- [ ] §3.1 的七条硬禁止一条都没碰？
- [ ] 全量 unit 用例绿（不因本次改动新增失败）？
- [ ] 新增/修改的 handler 是否只返回 `PartialAnswer`、未自行发送？
- [ ] 模型/工具失败路径是否都会告知用户？
- [ ] 若引入新词表/正则，是否说明"为什么不能放在注册表/结构化字段里"？
- [ ] 是否更新了本文件 §6 的债务清单（删掉的补丁要划掉）？

---

## 9. 术语

- **快路径（fast path）**：不经过 ReAct 的确定性处理（查人、查构建、查群成员），优势是延迟与稳定性。
- **不可信来源**：`rule-fallback` / `rate-limit` 等非模型、非向量路由的意图来源。
- **覆盖（coverage）**：一条消息的多个诉求是否都被答复。
- **降级**：模型或工具不可用时用确定性手段作答；**必须显式告知用户**，不得伪装成正常答案。

---

## 10. 评测口径（唯一 KPI）

**主 KPI 是答案，不是意图标签。** `evals/dataset.py` 的 `GOLD_CASES` 只测分类准确率，属于诊断指标，
**禁止**用它来判断「这次改动是否让机器人变好了」——否则必然回到"加规则刷分"。

答案级评测（`evals/answer_eval.py` + `evals/answer_cases.json`）：

| 指标 | 口径 | 目标 |
|---|---|---|
| `forbidden_rate` 禁止项违规率 | `must_not` 命中 / 总数（跑题、编造） | **0**，>0 拒绝合入 |
| `fact_hit_rate` 事实命中率 | `must_facts` 命中 / 总数 | ≥ 0.95 |
| `coverage_rate` 覆盖达成率 | `must_cover` 全覆盖的用例占比 | ≥ 0.95 |
| `abstain_accuracy` 弃权正确率 | 该弃权时弃权、不该弃权时不弃权 | ≥ 0.90 |
| `pass_rate` 用例通过率 | 全部断言通过 | 单调不降 |

流程：

```powershell
python -X utf8 evals/run_answer_evals.py selftest                    # 判分器自检（CI 必跑）
python -X utf8 evals/run_answer_evals.py capture  --since 2026-12-08  # 从 journal 抽真实答复
python -X utf8 evals/run_answer_evals.py score --answers <jsonl>      # 出指标
```

- 每起线上事故**必须**回填一条用例（`evals/answer_cases.json`，带 `trace` 溯源）。
- 真实答复的采集点：`reply_bot` 的 `turn.answered` 事件（`EVAL_CAPTURE=0` 可关闭），
  记录问题与答复原文；它是观测，**不得**参与任何业务判断。
- 采集/判分都遵守"先代码判分，再 LLM 判分，最后人工抽检"，能确定性判的不交给模型。
