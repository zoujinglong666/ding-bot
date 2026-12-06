# Agent 平台架构调研与优先级路线

> 日期：2026-12-04  
> 状态：调研完成，平台基座已按优先级实施（2026-12-04）  
> 目的：把 GitHub 上主流 Agent 框架的可借鉴点，映射到本项目现有模块，明确哪些能力是 P0、哪些可以后置。

---

## 0. 实施状态（2026-12-04）

| 模块 | 状态 | 实现 |
|---|---|---|
| 智能意图层 | 已完成 | `agent_core/intent_layer.py`、scope、冲突改写、badcase 回归 |
| Journal | 已完成骨架并接入主链 | `agent_core/journal.py`；turn / intent / context / model / tool / reply 事件 |
| PolicyGate | 已完成骨架并接入工具执行 | `agent_core/policy_gate.py`；allow/ask/deny、批量写保护 |
| ToolSpec | 已完成骨架 | `agent_core/tool_spec.py`；副作用、幂等、权限、延迟加载元信息 |
| Observability | 已完成骨架 | Journal / Trace / 控制台 / 写审计统一写入 `agent_logs.sqlite` |
| Run/Session/Task | 已完成模型 | `agent_core/run_context.py`；预算、取消、步骤与工具调用计数 |
| Agent Gateway | 已完成归一化层 | `agent_core/gateway.py`；群聊/单聊/触发器统一 `RunRequest` |
| Context Manager | 已完成投影骨架 | `agent_core/context_builder.py`；按来源与优先级构建上下文 |
| Skill Registry | 已升级 | `agent_core/skills.py`；名称级披露、命中后加载 |
| Memory Router | 已接入主链 | `agent_core/memory_router.py`；recall_layers/write/forget/compile_context，含分层审计 |
| Event Bus | 已完成骨架 | `agent_core/event_bus.py`；发布订阅并写入 Journal |

说明：本轮是“平台化骨架 + 主链接入”，不改变既有业务工具的实现细节；后续可按模块独立演进。

---

## 1. 结论摘要

你给出的模块拆分方向是正确的。行业里的成熟方案并不是简单地“多接几个框架”，而是把几个边界立住：

1. **Journal 是事实源，Prompt 只是投影**
2. **Runtime 是围绕不可信模型的协调器，不是模型 API 包装器**
3. **Thin core, fat plugins：核心只负责正确、安全、可恢复**
4. **工具调用必须校验参数、权限、副作用和幂等性**
5. **Sessions / Guardrails / Tracing 是一等公民**
6. **工具与技能要按需发现、渐进式披露，而不是全量塞进上下文**

对本项目而言，不建议整体迁移到 LangGraph 或 OpenAI Agents SDK。  
正确做法是：**借鉴边界设计，不重写现有业务工具链。**

---

## 2. 调研来源

| 来源 | 借鉴点 |
|---|---|
| `maxseo/sinty` | Thin core / fat plugins、journal truth、context projection、protocol first、model untrusted |
| `jmenzies722/ai-platform-engineer` | Agent Runtime invariants、authority、budget、deadline、cancellation、工具参数校验、幂等 |
| `openai/openai-agents-python` | Agents、Tools、Guardrails、Handoffs、Sessions、Tracing、Sandbox |
| `langchain-ai/langgraph` | State、checkpoint、interrupt、durable execution、条件边 |
| `google/adk-python` | Agent、Runner、Session、State、Tools、Memory、Graph Workflow |
| Anthropic Advanced Tool Use | Tool Search、Tool Examples、Programmatic Tool Calling、defer loading |
| `anthropics/skills` | Agent Skills、渐进式披露、目录化技能资产 |

---

## 3. 六个最值得借鉴的方向

| 优先级 | 方向 | 核心思想 | 对本项目的影响 |
|---|---|---|---|
| **P0** | Journal is truth | 事件日志才是事实源，Prompt 只是每轮投影出来的视图 | 解决日志散落、状态不可回放、问题难定位 |
| **P0** | Model output untrusted | 模型输出只是意图，参数、权限、副作用必须由 Runtime 校验 | 防止错误意图直达快路径，避免“群里几个人答 128 人”类问题 |
| **P0** | Tool Runtime 强契约 | 工具需要 schema、权限、副作用、幂等、回执 | 支撑后续工具规模扩大与写操作安全 |
| **P0** | 结构化 Trace | 每次运行可追踪 intent、context、model、tool、reply | 线上问题可定位、badcase 可回放 |
| **P1** | Durable execution | checkpoint / interrupt / resume | 支持取消、恢复、长任务、人工审批 |
| **P1** | Sessions / Guardrails 一等公民 | 会话历史、输入输出校验独立成模块 | 统一群聊/单聊/回调链路的语义边界 |
| **P2** | 动态工具发现 | 不把所有工具 schema 一次性塞进上下文 | 工具规模变大后控制 token 与误选率 |
| **P2** | Skills 渐进式披露 | 先给名称和简介，命中后再加载完整说明 | 支撑非工程师维护领域技能 |
| **P3** | 长期记忆 / 事件驱动 | 跨会话记忆、经验沉淀、定时任务、主动通知 | 业务确实需要时再引入 |

---

## 4. 模块映射与优先级

### 4.1 Agent Gateway

**优先级：P1**

当前实现：

- `reply_bot.py` 的群消息监听
- `bot.py` 的单聊 / outgoing 回调
- `push_bot.py` 的定时推送
- GitLab / Jenkins 事件

建议：

- 统一归一化为 `RunRequest`
- Gateway 只做接入、鉴权、格式归一和投递
- Gateway 不做推理、不做工具选择

目标结构：

```text
RunRequest(
  source,
  actor,
  session_id,
  payload,
  authority,
  budget,
  timestamp
)
```

---

### 4.2 Session & Task Management

**优先级：P1**

当前实现：

- `chat_id`
- `busy_convs`
- `group_pending`
- `pending_clarifies`
- `runtime_state.json`

问题：

- 状态分散
- 缺统一 `run_id`
- 取消、恢复、回放能力弱

建议：

- `Session = 一个群或单聊的长期会话线`
- `Run = 一次用户请求对应的执行`
- `Step = 一次模型调用或工具调用`
- `Checkpoint = 每步后的可恢复状态`

借鉴 LangGraph 的 `thread_id + checkpoint + interrupt`。

---

### 4.3 Model Gateway

**优先级：P1**

当前实现：

- `model_gateway.py`
- `DualModelClient`
- Agnes 主模型
- OpenRouter 备用模型
- 429 自动切换

已有能力较完整，建议补充：

- 每次调用记录 model、prompt version、tokens、cost、latency
- 每次 Run 绑定预算：最大轮数、工具调用数、token / 成本
- fallback reason 写入 trace

---

### 4.4 Agent Runtime

**优先级：P0**

当前实现：

- `worker()`
- `_handle_event_impl()`
- 快路径族
- `answer_with_tools()`
- `_make_plan()`

建议对齐 Sinty 的 Turn Loop：

```text
context.build
→ model.request
→ journal record
→ model.response
→ tool calls
→ journal record
→ repeat until done / budget / blocked / cancelled
```

关键认知：

> Runtime 是围绕不可信模型的持久化协调器，不是模型 API 包装器。

已完成的智能意图层是这一步的起点。

---

### 4.5 Context Manager

**优先级：P2**

当前实现：

- `_recent_context`
- `compact_history`
- `INTENT_SYSTEM_PROMPT`
- prompt block 拼接

建议：

```text
Journal + Memory + Skills + Policy + IntentDecision
        ↓
context.builder
        ↓
context transforms
        ↓
messages + tools
```

原则：

- Prompt 不作为事实源
- 每轮从 Journal / Memory / Decision 重建
- compaction 只影响投影，不破坏原始数据
- 每个 context block 记录来源

---

### 4.6 Tool Runtime

**优先级：P0**

当前实现：

- `TOOL_REGISTRY`
- `_intent_allowed_tools`
- `decide_planner_tools`
- `agent_core/tool_result.py`
- `tool_evidence.py`

建议每个工具逐步增加元信息：

```text
input_schema
output_schema
input_examples
side_effects
idempotent
required_permissions
cost_hint
latency_hint
defer_loading
keywords
```

执行顺序：

```text
参数校验
→ 权限判断
→ PolicyGate
→ invocation key
→ 执行
→ receipt
→ 结果裁剪
```

重点：

- 写操作必须有权限和回执
- 不确定超时不能盲目重试
- 工具结果先裁剪再进模型上下文

---

### 4.7 Skill Registry

**优先级：P2**

当前实现：

- `agent_core/skills.py`
- `SKILLS`

建议借鉴 Anthropic Skills 的三级渐进式披露：

```text
Level 1: 技能名称和一句描述，常驻
Level 2: SKILL.md / 技能说明，命中后加载
Level 3: 脚本、模板、资源文件，按需读取
```

价值：

- 降低上下文占用
- 让领域专家维护技能
- 一个 Skill 可封装多工具工作流

---

### 4.8 Memory

**优先级：P2（2026-12-06 已按 Anthropic《The Components of Agent Memory》完成 v1 改造）**

当前实现：

- `memory_store.py`：atoms（语义）+ episodes（情景）+ procedures（程序）三层持久化
- `agent_core/memory_router.py`：recall/write/forget/compile_context 统一入口
- `agent_core/dreaming.py`：离线校验、去重、反思、衰减
- `histories.json` / `session.py` / `context.py`：working memory

已落地：

- recall / write / forget 分开，并写 `memory.recall` / `memory.forget` 审计
- journal 作为 ground truth，summary 不污染原始 transcript
- 长期记忆带来源、置信度、显著性、访问次数、dream_state 与有效期
- 每轮只召回一次，顶层最多注入 20 条 / 25KB
- 未来扩展点：LLM 反思（当前 dreaming 为确定性实现，零额外 token）

---

### 4.9 Guardrails

**优先级：P0**

当前实现：

- `is_admin`
- `mask_sensitive`
- `tool_evidence`
- 隐私拒答
- 写操作门禁

建议统一成：

```text
PolicyGate:
  allow / ask / deny
```

判定维度：

- 工具
- 数据源
- 读 / 写
- 群 / 个人
- admin / owner / normal
- 成本
- 不可逆操作
- 外部网络访问

原则：

> 安全不能靠 Prompt，必须由 Runtime 执行。

---

### 4.10 Persistence

**优先级：P0**

当前实现：

- `runtime_state.json`
- `histories.json`
- `build_state.json`
- `gitlab_state.json`
- `memory_store`

建议新增最小 Journal，先记录：

```text
turn.started
intent.decided
context.built
model.called
tool.called
tool.completed
tool.failed
reply.sent
turn.completed
```

每条事件带：

```text
trace_id
run_id
session_id
step
actor
payload
cost
error
timestamp
```

---

### 4.11 Observability

**优先级：P0**

当前实现：

- `reply_bot.out.log`
- `[trace=xxx]`
- `[INTENT-LAYER]`
- `[REPLY][TAG]`

建议升级为结构化 Trace：

```text
Trace
└─ Run
   ├─ IntentDecision
   ├─ ContextBuild
   ├─ ModelCall
   ├─ ToolCall
   ├─ ToolResult
   └─ Reply
```

记录：

- model / prompt / policy / tool 版本
- intent scope / conflicts / raw intent
- tokens / cost / latency
- 工具成功失败
- 最终回复状态

---

## 5. 分阶段路线

### 阶段一：基础执行能力

**状态：大部分已完成**

已有：

- 模型接入
- Agent Loop
- 工具注册
- 意图路由
- 基础日志
- 智能意图层

待补：

- P0：RunRequest 归一化
- P0：结构化 Trace
- P0：工具调用 receipt

---

### 阶段二：运行时可靠性

**当前重点：P0**

必须做：

1. P0：`EventJournal` 最小版
2. P0：`PolicyGate`
3. P0：`ToolSpec` 升级
4. P0：工具 schema 校验
5. P0：invocation key / 幂等
6. P1：deadline / budget / cancel
7. P1：Run / Session / Task 数据模型

这一步做完，才适合继续扩大工具和技能规模。

---

### 阶段三：上下文与能力扩展

后置项：

- P2：Skills 渐进式披露
- P2：动态工具发现
- P2：Context Projection Pipeline
- P2：工具结果裁剪
- P2：复杂任务代码化编排

---

### 阶段四：长期运行能力

按业务需求引入：

- P3：长期记忆
- P3：事件驱动
- P3：定时任务
- P3：主动通知
- P3：经验沉淀

现有 `push_bot.py`、GitLab 提交播报、日报已经是第四阶段的雏形。

---

## 6. P0 实施清单

### P0-1：EventJournal 最小版

**目标**：让每次运行有可回放的事件轨迹。

建议文件：

```text
agent_core/journal.py
```

最小事件：

```text
turn.started
intent.decided
context.built
model.called
tool.called
tool.completed
tool.failed
reply.sent
turn.completed
```

验收：

- 每个用户请求生成 `trace_id`
- 关键节点都有事件
- 能从日志还原一次 badcase 的完整链路

---

### P0-2：PolicyGate

**目标**：统一权限、安全和合规判断。

建议文件：

```text
agent_core/policy_gate.py
```

接口语义：

```text
allow / ask / deny
```

验收：

- admin 判断统一收口
- 读写权限分离
- 群范围与个人范围分离
- 写操作有明确授权
- 敏感信息脱敏统一收口

---

### P0-3：ToolSpec 升级

**目标**：让工具从函数表升级为有契约的资产。

改造对象：

```text
TOOL_REGISTRY
```

新增字段：

```text
input_schema
input_examples
side_effects
idempotent
required_permissions
defer_loading
cost_hint
```

验收：

- 工具执行前做 schema 校验
- 写工具有权限和回执
- 工具可声明是否幂等
- 长尾工具可延迟加载

---

### P0-4：结构化 Trace

**目标**：线上问题可定位、badcase 可回放。

验收：

- `[INTENT-LAYER]` 已接入
- tool call 有统一 trace
- model call 有 model / latency / tokens
- reply 有 tag 和成功失败状态
- 日志可从文本逐步升级为 JSONL

---

### P0-5：智能意图层

**状态：已完成**

已实现：

- `group_members`
- `scope`
- 冲突检测
- 快路径 scope 守卫
- 群聊/单聊接入
- badcase 回归测试

---

## 7. 不想做的事

为了避免过度工程，当前明确不做：

- 不整体迁移到 LangGraph
- 不引入 OpenAI Agents SDK 作为运行时
- 不一次性实现完整长期记忆
- 不重写所有工具
- 不做大规模插件进程隔离
- 不引入复杂多 Agent 编排

原因：当前项目业务逻辑重、工具多、钉钉场景强，先立边界，再逐块替换。

---

## 8. 推荐顺序

```text
P0 智能意图层              已完成
P0 EventJournal 最小版      下一步
P0 PolicyGate               第二步
P0 ToolSpec 升级            第三步
P0 结构化 Trace             伴随前三项一起做
P1 Run / Session / Task
P1 deadline / budget / cancel
P2 Skills / 动态工具发现
P2 Context Projection
P3 Memory / 定时任务 / 主动通知
```

---

## 9. 一句话判断

当前项目最缺的不是更多 Agent 能力，而是：

> **可回放的事件日志、可执行的权限边界、可治理的工具契约。**

这三项做完，后续 Skills、Memory、多 Agent、长期运行才有稳定地基。
