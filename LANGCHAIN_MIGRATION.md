# LangChain 增量改造方案

| 项 | 内容 |
|---|---|
| 目标 | 把大模型调用、提示词、输出解析、工具调用与数据检索统一封装为可复用链式组件 |
| 原则 | **保留现有业务逻辑与对外接口；增量替换，不重写；功能对等、性能不降级** |
| 状态 | 已完成增量桥接（`langchain_bridge/`，默认关闭、按链/按图灰度）；真实模型逐链灰度与 p95 对比待上线后完成 |
| 关联 | `V2_DESIGN.md`、`AGENT_DESIGN.md`、`evals/` |

---

## 1. 改造目标与边界

### 1.1 目标

1. 统一模型调用入口：所有 `AsyncOpenAI` 直调收敛到 LangChain 模型适配器。
2. 统一提示词管理：把散落在代码里的 system/user prompt 提取为可版本化的 `ChatPromptTemplate`。
3. 统一输出解析：意图、规划、工具路由、校对等 JSON 输出走统一的 parser + 现有 normalizer。
4. 统一工具封装：现有 `TOOL_REGISTRY` 映射为 LangChain `StructuredTool`，但执行仍经过现有写网关。
5. 统一检索接口：钉钉文档、群消息、通讯录、联网搜索、长期记忆映射为 LangChain `Retriever`。
6. 保持 Harness 不变量：权限、回执、幂等、隐私、证据门禁、V2 任务状态机不交给 LangChain Agent 自行决定。

### 1.2 明确不改造的部分

以下内容保持原样，避免破坏现有可靠性：

- `tool_evidence.py` 的写操作网关、`validate_write_action`、`verify_grounding`
- `agent_core/outbox.py` 的幂等与回执对账
- `v2_task_state.py` / `v2_build_flow.py` 的 V2 任务状态机
- `agent_core/policies.py` 的策略路由（第一阶段仅暴露为 Skill，不迁到 LangChain AgentExecutor）
- `media_tools.py` 的图片/视频裸 HTTP 调用（后续阶段再评估）
- `memory_store.py` 的 SQLite 持久化与审核机制（只做 Retriever 适配，不改存储）

---

## 2. 现状梳理

### 2.1 模型调用

- 客户端：`reply_bot.py:172` `ai_client = AsyncOpenAI(...)`，模型 `AGNES_MODEL = agnes-3.0-flash`。
- `reply_bot.py` 内 9 个 `ai_client.chat.completions.create` 调用点：

| # | 位置 | 函数 | 用途 |
|---|---|---|---|
| 1 | `reply_bot.py:1351` | `route_intent` | Sys1 三分类意图路由（answer/tool/clarify） |
| 2 | `reply_bot.py:1380` | `_gen_clarify_options` | 澄清问题与候选项生成 |
| 3 | `reply_bot.py:1789` | `_tool_choice_llm` | 工具路由决策 |
| 4 | `reply_bot.py:1935` | `_make_plan` | 工具计划生成 |
| 5 | `reply_bot.py:2101` | `answer_with_tools` | 回答生成 + ReAct 工具循环 |
| 6 | `reply_bot.py:2229` | 入站图片描述 | 图片理解 |
| 7 | `reply_bot.py:2473` | `classify_intent_llm` | 主意图识别 |
| 8 | `reply_bot.py:2666` | `_rewrite_grounded` | 证据重写 / 事实校对 |
| 9 | `reply_bot.py:2873` | `_resolve_title_taxonomy` | 组织架构类别口径解析 |

- 其他入口：`bot.py:66`（简单聊天）、`push_bot.py:73`（每日推送文案）。

### 2.2 提示词

- `agent_intent.py:437` `INTENT_SYSTEM_PROMPT`
- `agent_planning.py:1` `PLANNER_SYSTEM`
- `reply_bot.py:548` `build_messages` 主 system prompt
- 内联提示词：路由、澄清、工具路由、校对员、组织解析等 6 处

### 2.3 工具与检索

- 注册表：`reply_bot.py:868` `TOOL_REGISTRY`
- 执行入口：`reply_bot.py:1150` `run_tool_structured`
- 工具实现：`document_tools.py`、`chat_tools.py`、`directory_tools.py`、`office_tools.py`、`web_search.py`、`media_tools.py`
- 检索实现：
  - 钉盘/文档：`document_tools.py:94 dws_drive_search`
  - 群消息：`chat_tools.py search_chat`
  - 通讯录：`directory_tools.py search_contact/user_detail`
  - 联网：`web_search.py:15 _tool_search_web`
  - 长期记忆：`memory_store.py:289 recall()`（2-gram 词法召回，无向量检索）

### 2.4 可观测性

- `reply_bot.py:275-366`：`request_trace.jsonl`、`metrics.json`、`health.json`
- 当前缺 LLM 调用级 token / 耗时 / 提示词快照埋点。

---

## 3. 模块对应关系

### 3.1 模型与链

| 现有模块 / 函数 | LangChain 组件 | 转换方式 | 保留的现有逻辑 |
|---|---|---|---|
| `ai_client = AsyncOpenAI(...)` | `langchain_openai.ChatOpenAI` | 新建 `langchain_bridge/llm.py` 统一创建模型，兼容 `base_url / api_key / model` | `AGNES_MODEL`、`_model_blocked()`、限流冷却、超时控制 |
| `classify_intent_llm` 的模型调用 | `ChatPromptTemplate + ChatOpenAI + JsonOutputParser` 组成 `intent_chain` | 只替换模型调用与 JSON 解析；后处理硬覆盖保持 | `classify_intent()` 规则兜底、`_normalize_intent_result()`、联系方式/联网强制覆盖、意图 memo |
| `route_intent` | `route_chain` | prompt + model + parser | 10 分钟缓存、失败返回 None |
| `_gen_clarify_options` | `clarify_chain` | prompt + model + parser | 选项少于 2 个时降级 |
| `_tool_choice_llm` | `tool_choice_chain` | prompt + model + parser | 词法粗筛 `_lexical_shortlist`、意图白名单交集 |
| `_make_plan` | `plan_chain` | `PLANNER_SYSTEM` 作为 `ChatPromptTemplate` | 步骤校验、过滤写操作、补 `search_chat`、`_parse_json_obj` |
| `answer_with_tools` 的模型调用 | `answer_chain` | 只封装 prompt + model 调用，**ReAct 循环仍由 Harness 控制** | `[TOOL]` 协议、4 轮上限、证据门禁、生成后校验 |
| `_rewrite_grounded` | `rewrite_chain` | prompt + model | violations 注入、重写失败模板兜底 |
| `_resolve_title_taxonomy` | `taxonomy_chain` | prompt + model | `EXEC_TITLE_INCLUDE/EXCLUDE` 默认口径 |
| 图片理解调用 | `vision_chain` | prompt + model（多模态 message） | 图片下载、base64、150 字描述要求 |

### 3.1.1 LangGraph 适用流程

LangGraph 不用于普通线性链，只用于**有状态、有条件分支、可能循环**的流程：

| 现有流程 | LangGraph 组件 | 说明 |
|---|---|---|
| `v2_build_flow.start_build_task` + `followup_build_task` | `StateGraph`：`understand → locate_build → read_log → decide → write_dm → receipt → finish` | 条件边由证据和回执决定；节点函数仍调用现有工具与写网关 |
| `answer_with_tools` 的 `[TOOL]` ReAct 循环 | `StateGraph`：`model → parse → tool → verify → (loop or finish)` | **可选**，且只在 `LANGGRAPH_FLOWS=answer_react` 时启用；4 轮上限、证据门禁、写网关保持 |
| `agent_core/outbox.py` 状态机 | 暂不迁 | 当前实现已是确定性状态机，迁移收益低于风险 |

Checkpointer 适配器：

- 新建 `langchain_bridge/checkpoint.py`，实现 LangGraph `BaseCheckpointSaver`。
- 底层复用现有 `TaskStore`（任务状态）和 `Outbox`（投递状态），**不引入新数据库**。
- 图状态只保存对象引用、证据 ID、投递指纹，不保存日志原文。

### 3.2 提示词

| 现有提示词 | LangChain 形式 | 备注 |
|---|---|---|
| `INTENT_SYSTEM_PROMPT` | `ChatPromptTemplate.from_messages([("system", PROMPT), ("human", "{input}")])` | 文案逐字复制，不重写语义 |
| `PLANNER_SYSTEM` | `ChatPromptTemplate`，`{tools}` / `{intent_hint}` 作为变量 | 保持 `_planner_catalog()` 生成逻辑 |
| `build_messages` 主 system prompt | `ChatPromptTemplate` 模板文件 | 时间基准、能力清单、工具协议原样保留 |
| 内联小提示词 | 各自独立 `PromptTemplate`，统一放 `langchain_bridge/prompts/` | 用文件名与常量名一一对应 |

提示词文件建议结构：

```text
langchain_bridge/
  prompts/
    intent.py
    planner.py
    answer.py
    tool_choice.py
    clarify.py
    rewrite.py
    taxonomy.py
    vision.py
```

### 3.3 工具

| 现有工具 | LangChain 组件 | 说明 |
|---|---|---|
| `TOOL_REGISTRY` 中只读工具 | `StructuredTool.from_function` | `name / description / args_schema` 从现有 `desc / params / run` 映射 |
| `run_tool_structured` | `RunnableLambda` | 保留缓存、超时、`ToolResult` 结构化、写网关 |
| 写工具 `send_dm / send_group_message / trigger_build / memory_save` | 仍由 `run_tool_structured` 执行 | **不作为可直接调用的 LangChain Tool 暴露给 AgentExecutor** |
| `_lexical_shortlist` + `_tool_choice_llm` | `ToolSelector`（自定义 Runnable） | 先用现有粗筛，再调用 tool_choice_chain |

### 3.4 检索

| 现有检索 | LangChain 组件 | 说明 |
|---|---|---|
| `document_tools.dws_drive_search` | `DocumentRetriever(BaseRetriever)` | 内部仍调现有函数，不改缓存与重试 |
| `chat_tools.search_chat` | `ChatRetriever(BaseRetriever)` | 输出保留 `time / sender / raw / messageId` |
| `directory_tools.search_contact/user_detail` | `DirectoryRetriever(BaseRetriever)` | 权限过滤保持 |
| `web_search._tool_search_web` | `WebRetriever(BaseRetriever)` | Tavily 配置保持 |
| `memory_store.recall()` | `MemoryRetriever(BaseRetriever)` | 2-gram 打分保持不变，不引入向量库 |

### 3.5 记忆与可观测性

| 现有 | LangChain 组件 | 说明 |
|---|---|---|
| `histories` + `compact_history()` | `BaseMemory` 适配器 | 底层仍是 `histories.json` 和 `TaskStore` |
| `memory_store` | `BaseMemory` 适配器 | 只封装 `recall()` / `save_candidate()` |
| `_trace_set / _trace_add / record_request` | 自定义 `CallbackHandler` | 把 LangChain 链的开始/结束/错误映射到现有 trace 系统 |
| token / 耗时埋点 | 同一 CallbackHandler 新增字段 | 补当前 LLM 调用级可观测性空白 |

---

## 4. 依赖调整

`requirements.txt` 增量添加，不删除 `openai`：

```text
langchain-core>=0.3.0
langchain-openai>=0.2.0
langgraph>=0.2.0
pydantic>=2.0
```

选择说明：

- 只引入 `langchain-core` + `langchain-openai`，不引入 `langchain` meta 包，减少依赖面。
- `langgraph` **选择性引入**：只用于显式状态机/有环工作流的场景（见阶段 3.5），不用于普通线性链。
- 不引入向量数据库依赖，因为现有检索是 DWS CLI / HTTP / 2-gram。
- `openai>=1.0.0` 保留，`langchain-openai` 底层复用。

---

## 5. 配置项变更

新增环境变量，全部默认关闭或无感：

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `LANGCHAIN_ENABLED` | `false` | 全局开关；关闭时完全走现有代码 |
| `LANGCHAIN_CHAINS` | 空 | 逗号分隔，逐个启用：`intent,route,clarify,roleplay,tool_choice,planner,answer,rewrite,taxonomy,vision` |
| `LANGGRAPH_FLOWS` | 空 | 逗号分隔，选择性启用状态图：`v2_build,answer_react`；未列出的流程保持现有函数 |
| `LANGCHAIN_MODEL` | 空（回退 `AGNES_MODEL`） | 允许单独指定链模型 |
| `LANGCHAIN_TIMEOUT` | 空（沿用各调用点现有 timeout） | 统一超时上限 |
| `LANGCHAIN_SHADOW` | `false` | 影子模式：新旧链都跑，只记录差异，不采用新结果 |
| `LANGCHAIN_TRACING` | `false` | 默认不开启 LangSmith，避免外发数据 |
| `LANGCHAIN_PROMPT_VERSION` | `v1` | 提示词模板版本标识，写入 trace |

现有配置不变：`AGNES_API_KEY`、`AGNES_BASE_URL`、`AGNES_MODEL`、`TAVILY_API_KEY`、`V2_*` 开关等。

---

## 6. 分阶段实施

### 阶段 0：适配层与开关（零行为变化）

- 新增 `langchain_bridge/` 包：`llm.py`、`callbacks.py`、`prompts/`、`chains/`。
- 所有链在 `LANGCHAIN_ENABLED=false` 时不实例化、不加载模型。
- 运行结果必须与当前代码完全一致；只跑现有 214 项测试与 50 条基线。

### 阶段 1：纯文本结构化链

优先迁移无副作用、输入输出明确的链：

1. `intent_chain`
2. `route_chain`
3. `clarify_chain`
4. `rewrite_chain`
5. `taxonomy_chain`

完成条件：

- 影子模式下新旧输出一致率 ≥ 99%（JSON 字段级比较）。
- `evals/run_evals.py` 与 `evals/v1_baseline.py` 全绿。
- `metrics.json` 的 p95 延迟增幅不超过 10%。

### 阶段 2：规划与工具路由

1. `tool_choice_chain`
2. `plan_chain`
3. `ToolSelector` Runnable

完成条件：

- planner 不输出写工具（现有 `planner_excludes` 检查继续有效）。
- 工具选择结果与旧版一致率 ≥ 98%。
- 写网关拒绝率不下降。

### 阶段 3：工具与检索适配

1. `StructuredTool` 包装只读工具
2. `DocumentRetriever / ChatRetriever / DirectoryRetriever / WebRetriever / MemoryRetriever`
3. CallbackHandler 接入 trace

完成条件：

- 所有工具仍经过 `run_tool_structured`；写工具不能绕过网关。
- LLM 调用级 token / 耗时字段进入 trace。
- 检索结果文本与旧版一致。

### 阶段 3.5：LangGraph 状态流（选择性）

只在 `LANGGRAPH_FLOWS` 显式列出时启用：

1. **先做 `v2_build` 图**：把 `start_build_task` / `followup_build_task` 的分支编排成 `StateGraph`。
   - 节点内部仍调用现有 `v2_build_flow` 函数或同一组工具函数。
   - 条件边：证据是否支持依赖问题、是否要求私聊、回执是否成功、是否已锁定。
   - checkpointer 复用 `TaskStore` + `Outbox`。
2. **再评估 `answer_react` 图**：把 `[TOOL]` 循环改造成图，但写工具执行仍走 `run_tool_structured`。

完成条件：

- V2 四条终态路径（成功 / 条件不成立 / 证据不足 / 投递超时）与现有实现完全一致。
- 重启后任务对象与投递状态仍可从现有存储恢复，不新增数据库。
- 影子模式下图的每一步状态可回放、可审计。
- 不出现重复投递、无回执声称成功、发错人或群。

### 阶段 4：回答链（谨慎）

- 只把 `answer_with_tools` 里的 prompt + model 调用替换成 `answer_chain`。
- ReAct 循环、`[TOOL]` 协议、证据门禁、4 轮上限仍由 Harness 控制。
- 不直接使用 LangChain `AgentExecutor`，除非后续有明确收益。

完成条件：

- 21 条确定性黄金集 + 50 条标注案例 + V2 四条终态路径全部通过。
- 关键错误四项为 0。
- 首响、模型调用次数、追问次数无退化。

---

## 7. 功能对等与性能保障

### 7.1 对等策略

- 提示词逐字迁移，新增测试对提示词做哈希断言，防止漂移。
- 保留 `_parse_json_obj`、`_normalize_intent_result`、`verify_grounding` 等后处理。
- 每条链保留原有 fallback：模型失败时仍走规则兜底或模板。
- 影子模式同时执行旧链和新链，只记录差异，不改变用户可见结果。

### 7.2 性能指标

对比同一任务集在新旧模式下的：

- p95 / avg 延迟
- 每请求模型调用次数
- 输入 / 输出 token
- 工具调用成功率
- FAQ / 意图 memo 命中率
- 关键错误数

阈值：p95 延迟增幅 ≤ 10%，模型调用次数不得增加，关键错误为 0。

### 7.3 回归资产

沿用现有：

- `tests/`（当前 214 passed, 21 skipped）
- `evals/cases.json`（21 条确定性检查）
- `evals/v1_cases.json`（50 条标注案例）
- `evals/fixtures/build_flow.json`（V2 四条终态）
- `evals/shadow.py`（只规划不外发）

---

## 8. 回滚方式

### 8.1 一键回滚

```text
LANGCHAIN_ENABLED=false
```

所有链回到现有直调函数；LangGraph 流程也一并停用；`langchain_bridge/` 不再参与请求处理。

### 8.2 按链 / 按图回滚

```text
LANGCHAIN_CHAINS=intent,route
LANGGRAPH_FLOWS=
```

未列出的链保持原实现；`LANGGRAPH_FLOWS` 置空即回退到现有 `v2_build_flow` 函数和 ReAct 循环。

### 8.3 依赖回滚

删除 `requirements.txt` 新增四行并重装依赖即可；`langgraph` 可单独删除而不影响其他 LangChain 链；无数据库迁移，无状态迁移。

### 8.4 提示词回滚

`LANGCHAIN_PROMPT_VERSION` 切回旧版本标识；提示词模板文件按版本保留，不覆盖旧文件。

### 8.5 数据外发风险

- `LANGCHAIN_TRACING=false` 默认不开启 LangSmith。
- 影子模式只在本地记录差异，不调用额外外部服务。
- 现有 `request_trace.jsonl` 继续只存 question_sha，不存原文。

---

## 9. 风险与应对

| 风险 | 应对 |
|---|---|
| LangChain parser 与现有 JSON 容错不一致 | 保留 `_parse_json_obj` 与 normalizer 作为最后一道处理 |
| 抽象层增加延迟 | 全异步链；不额外调用模型；复用现有缓存 |
| 工具 schema 与现有 `params` 不一致 | 由 bridge 自动生成 `args_schema`，不手改工具函数 |
| 提示词漂移 | 逐字复制 + 哈希测试 + 版本标识 |
| AgentExecutor / LangGraph 节点绕过写网关 | 写工具不暴露给 LangChain Agent；图节点仍调用 `run_tool_structured` 或现有 V2 写网关 |
| LangGraph 图状态与现有 TaskStore/Outbox 不一致 | checkpointer 只存对象引用与证据 ID；四条终态影子回放；不引入新 DB |
| 依赖升级破坏兼容 | 固定最小版本，先在影子模式验证 |
| token 成本不可见 | CallbackHandler 补齐调用级 token 与耗时埋点 |

---

## 10. 验收结果（2026-12-03）

| 检查项 | 结果 | 说明 |
|---|---|---|
| `LANGCHAIN_ENABLED=false` 全量回归 | 通过 | `225 passed, 21 skipped`；显式设置关闭并同时打开链/图白名单再跑仍为 `225 passed, 21 skipped` |
| 标注基线 | 通过 | 确定性 `21/21`、标注回放 `50/50`；但 `real_deidentified_cases=0`，发布门槛 `met=false`，这是既有数据缺口，不是本次改造引入 |
| 黄金集 | 通过 | `python evals/run_evals.py`：`21/21 passed` |
| 按链开启的单元验证 | 通过（mock） | `tests/test_langchain_bridge.py` 覆盖开关、参数透传、链失败回落、route 采纳链结果；真实模型逐链灰度待上线后做 |
| LangGraph 入口 | 通过（离线回放） | `v2_build` 开启时走图，图失败回落原流程；修复了"追问轮误重跑 start 节点"的问题 |
| 写工具不可绕过 | 通过 | `build_read_tools()` 跳过 `send_dm` / `send_group_message` / `trigger_build` 等写工具，仍由原写网关执行 |
| 多模态透传 | 通过 | vision 链保留 `image_url` block，不再被 `str()` 字符串化 |
| trace 回调 | 通过（单元） | `LANGCHAIN_TRACING=true` 时记录链名、调用次数与 token；真实模型灰度再核对耗时字段 |
| p95 延迟增幅 ≤ 10% | 待灰度实测 | 结构上是"一次调用换一次调用"，默认关闭时无额外开销；未做真实 p95 A/B |
| 模型调用次数不增加 | 代码结构保证，待灰度核对 | 未引入额外模型调用；影子/对比模式未实现 |
| 影子模式差异审计 | 未实现 | 本轮先保证功能对等与一键回滚；如需差异回放再补 |
| 提示词哈希测试 | 未实现 | 提示词仍由原调用点持有，`ChatPromptTemplate` 统一承载；文件化与哈希基线列为后续 |
| 一键回滚 | 通过 | `LANGCHAIN_ENABLED=false` 全量测试通过；`LANGGRAPH_FLOWS=` 时 V2 回到原函数 |

---

## 11. 结论

这次改造的本质不是把项目改成 LangChain 项目，而是把**模型调用、提示词、解析、工具、检索**这五类重复工程能力收敛成可复用链组件。

Harness 层——权限、证据、回执、幂等、隐私、任务状态——必须继续由确定性代码掌握。LangChain 负责让模型调用更一致、更容易观测和替换；LangGraph 只在 V2 构建排障、ReAct 循环这类有状态、有条件分支的流程中按需启用；业务正确性与安全边界不外包给框架。
