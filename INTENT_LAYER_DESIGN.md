# 智能意图层设计（Intent Decision Layer）

> 状态：方向已确认，待实施  
> 适用范围：群聊主链 `reply_bot.py`、单聊链路 `bot.py`、意图提示词 `agent_intent.py`、语义/策略层 `agent_core/`  
> 目标：把系统从「意图即路由」升级为「意图决策」，解决模型意图正确一半就直达快路径导致的答非所问。

---

## 1. 背景

### 1.1 触发事件

第二群「AI 应用开发交流」中，用户问：

```text
@智能小助手2 群里几个人
```

机器人回答：

```text
全集团（含子部门）共 128 人。
「示例公司」一级部门：董办（19 人）、财务部（35 人）……
```

而该群实际成员只有 2 人。

这是典型的 **范围错判**：

- 用户问的是「当前群人数」
- 模型给出的 `goal` 也是「统计本群当前总人数」
- 但最终执行的是「全集团人数统计」

### 1.2 日志证据

`reply_bot.out.log` 中的真实链路：

```text
[EVT] 张三@cidExample1==: '@智能小助手2 群里几个人'
[MSG] 张三@cidExample1==: 群里几个人
[trace=tdef5a852] [INTENT] source=llm intent=whole_org conf=0.95 goal=统计本群当前总人数 shape=count slots={'category': '全员'}
[REPLY][ORG] -> 张三: 成功
```

关键矛盾：

- `goal=统计本群当前总人数`
- `intent=whole_org`
- `slots.category=全员`

三者不一致，但下游没有任何一层发现。

---

## 2. 现有链路与根因

### 2.1 当前链路

```text
用户消息
  → fast_path_ok / extract_question
  → classify_intent_llm                # 一次 LLM 分类
  → need_clarify / multi_task / image / build 等分支
  → _model_allows_fast_path 快路径族   # redpacket / whole_org / top_leader ...
  → dispatch_intent                    # 人员/文档明确意图
  → answer_with_tools
  → _make_plan                         # planner 选工具
  → 生成回复
```

关键代码位置：

- `reply_bot.py:4659`：调用 `classify_intent_llm`
- `reply_bot.py:4682-4784`：一系列快路径
- `reply_bot.py:4770-4775`：`whole_org` 快路径
- `reply_bot.py:3807-3833`：`maybe_answer_whole_org` 生成 128 人答案
- `chat_tools.py:174-193`：`_tool_list_group_members`，本应处理「群里几个人」
- `agent_intent.py:496+`：`INTENT_SYSTEM_PROMPT`
- `reply_bot.py:2791-2862`：`classify_intent_llm`
- `reply_bot.py:4179-4200`：`_FAST_PATH_MODEL_INTENTS` / `_model_allows_fast_path`

### 2.2 根因

1. **意图枚举缺少范围维度**  
   `agent_intent.py:518` 把 `whole_org` 定义为「整个集团/全公司/全员」。提示词只给 `category=全员/全集团` 两个值，没有「本群」这个合法范围。

2. **模型输出内部矛盾无人校验**  
   模型已经写出 `goal=统计本群当前总人数`，但 `intent=whole_org`、`category=全员`。下游没有比较 `goal`、`scope`、`slots` 是否一致。

3. **快路径把 intent 当最终结论**  
   `reply_bot.py:4770` 只看 `intent=whole_org` 就调用 `maybe_answer_whole_org`，然后直接 `return`。

4. **`maybe_answer_whole_org` 不校验范围**  
   `reply_bot.py:3814-3818` 只要求 `slots.category` 非空，不检查 `goal` 是否写着「本群」。

5. **正确工具被短路**  
   `_tool_list_group_members` 能正确返回本群成员，但快路径提前返回，规划器没有机会执行。

结论：**问题不在 webhook、不在多群路由、不在群成员接口，而在「意图 → 动作」之间缺少裁决层。**

---

## 3. 设计目标

### 3.1 目标

- 让意图结果带有明确的 **范围（scope）**，例如本群/本部门/全集团/外部。
- 在快路径执行前做 **一致性校验**，阻止 `intent`、`goal`、`slots` 互相矛盾的结论直达执行。
- 把「查什么」与「用什么工具查」显式绑定，减少 planner 误选。
- 保留现有 LLM 意图分类能力，不重写全部提示词体系。
- 对冲突问题提供可观测日志和可回归测试。

### 3.2 非目标

- 不替换 LLM，而是给 LLM 输出加一层结构化仲裁。
- 不改变现有工具实现，包括 `_tool_list_group_members`、`maybe_answer_whole_org` 等。
- 不做多轮对话状态机的全面重构。
- 不把每条消息都额外送一次大模型；只在冲突或低置信时触发仲裁。

---

## 4. 新方向：从「意图即路由」到「意图决策」

### 4.1 架构图

```text
用户问题
   │
   ▼
[规则快筛]  extract_question / 控制命令 / 图片 / 构建
   │
   ▼
[意图分类]  classify_intent_llm
   │  输出 raw_intent / goal / slots / answer_shape / confidence
   ▼
┌─────────────────────────────────────────────┐
│          智能意图层（新增）                  │
│  agent_core/intent_layer.py                 │
│                                             │
│  ① 范围识别：self / group / dept / org ...   │
│  ② 一致性校验：intent ↔ goal ↔ slots         │
│  ③ 冲突仲裁：规则优先，必要时 LLM 二次裁决    │
│  ④ 工具绑定：preferred_tools / evidence      │
│  ⑤ 路由决策：fast_path / policy / planner    │
└─────────────────────────────────────────────┘
   │  输出 IntentDecision
   ├──────────────► 快路径族（受 scope 约束）
   ├──────────────► dispatch_intent
   ├──────────────► PolicyRouter / SemanticDecision
   └──────────────► planner：_intent_allowed_tools ∩ decide_planner_tools
```

### 4.2 核心原则

- **意图不是最终结论，而是候选理解。**
- **范围必须先于工具。**
- **快路径必须声明自己适用的 scope。**
- **冲突宁可澄清，不要抢答。**
- **所有裁决结果必须可日志化、可回放。**

---

## 5. 核心数据模型：IntentDecision

新增 `agent_core/intent_layer.py`，定义：

```python
@dataclass(frozen=True)
class IntentDecision:
    intent: str
    raw_intent: str
    scope: str
    target: str
    answer_shape: str
    preferred_tools: tuple[str, ...]
    required_evidence: tuple[str, ...]
    route: str
    confidence: float
    conflicts: tuple[str, ...]
    rationale: str
    need_clarify: bool
    clarify_question: str
```

### 5.1 字段说明

| 字段 | 含义 | 示例 |
|---|---|---|
| `intent` | 裁决后意图 | `group_members` |
| `raw_intent` | 模型原始意图 | `whole_org` |
| `scope` | 查询范围 | `group` |
| `target` | 查询对象 | `当前群` / `研发中心` |
| `answer_shape` | 输出形态 | `count` |
| `preferred_tools` | 建议工具 | `("list_group_members",)` |
| `required_evidence` | 必须取证来源 | `("list_group_members",)` |
| `route` | 执行路由 | `fast_path` / `planner` / `clarify` |
| `confidence` | 裁决置信度 | `0.9` |
| `conflicts` | 检测到的矛盾 | `("goal=本群 与 intent=whole_org 冲突",)` |
| `rationale` | 裁决理由 | `问题含“群”范围词，且 goal 指向本群` |
| `need_clarify` | 是否需要澄清 | `false` |
| `clarify_question` | 澄清问题 | `你是想查本群人数还是全集团人数？` |

### 5.2 示例：群里几个人

```json
{
  "intent": "group_members",
  "raw_intent": "whole_org",
  "scope": "group",
  "target": "当前群",
  "answer_shape": "count",
  "preferred_tools": ["list_group_members"],
  "required_evidence": ["list_group_members"],
  "route": "fast_path",
  "confidence": 0.9,
  "conflicts": ["goal=统计本群当前总人数 与 intent=whole_org 冲突"],
  "rationale": "问题含范围词“群”，goal 指向本群，整群统计意图不成立",
  "need_clarify": false,
  "clarify_question": ""
}
```

---

## 6. Scope 与意图枚举

### 6.1 Scope

| scope | 含义 | 典型线索 |
|---|---|---|
| `self` | 提问者本人 | 我、我的、本人 |
| `group` | 当前群 | 群、本群、群里、当前群、群成员 |
| `dept` | 具体部门 | 研发中心、财务部、某部门 |
| `org` | 全公司/全集团 | 全集团、全公司、全员、整个公司 |
| `external` | 外部/联网 | 网上、天气、新闻、股价 |
| `unknown` | 无法判断 | 需要澄清或交给 planner |

### 6.2 新增/调整意图

| intent | 范围 | 工具 | 说明 |
|---|---|---|---|
| `group_members` | `group` | `list_group_members` | 新增：本群是什么群/群里有谁/群里几个人 |
| `whole_org` | `org` | 部门递归统计 | 仅全集团/全公司/全员 |
| `dept_members` | `dept` | `search_contact` / `list_group_members` | 具体部门人数或名单 |
| `unspoken` | `group` | `search_chat` + `list_group_members` | 谁没发言 |
| `redpacket` | `group` | `search_chat` | 群里红包记录 |
| `top_leader` | `org` | `search_contact` / `user_detail` | 全集团最高领导 |

`agent_intent.py` 的 prompt 需要补示例：

```text
问：群里几个人
答：{"intent":"group_members","goal":"统计当前群人数","scope":"group","answer_shape":"count",...}

问：全集团有多少人
答：{"intent":"whole_org","goal":"统计全集团总人数","scope":"org","answer_shape":"count",...}

问：研发中心有多少人
答：{"intent":"dept_members","goal":"统计研发中心人数","scope":"dept","dept":"研发中心","answer_shape":"count",...}
```

---

## 7. 决策流程

### 7.1 Stage 1：规则护栏（零延迟）

基于问题原文和模型输出做确定性检测：

- 出现 `群 / 本群 / 当前群 / 群里 / 群成员`，且 `intent=whole_org`：标记冲突。
- `goal` 含 `本群/当前群`，但 `scope=org`：标记冲突。
- `intent=whole_org` 且 `slots.category=全员`，但问题无组织范围词：降低置信度。
- `need_clarify=true` 且冲突未解：直接路由 `clarify`。

### 7.2 Stage 2：一致性校验

检查三元组：

```text
question 线索 ↔ goal ↔ intent/slots
```

不一致时进入仲裁。

### 7.3 Stage 3：冲突仲裁

优先级：

1. 问题原文中的显式范围词
2. `goal`
3. `slots`
4. `intent`

若仍无法判断，且 `confidence < 0.75`，才调用一次轻量 LLM 仲裁：

```text
给定问题、模型意图结果、候选 scope 列表，
输出最合理的 scope / intent / preferred_tools / rationale。
```

仲裁模型只做选择，不生成答案，提示词短、延迟低。

### 7.4 Stage 4：工具绑定

根据裁决后的 `intent + scope` 绑定工具：

- `group + count` → `list_group_members`
- `group + list` → `list_group_members`
- `org + count` → 部门递归统计
- `dept + count/list` → `search_contact` / 部门成员工具
- `external` → `search_web`

结果写入 `preferred_tools` 和 `required_evidence`。

### 7.5 Stage 5：路由决策

| route | 条件 |
|---|---|
| `fast_path` | 意图、范围、工具明确，且已有确定性处理器 |
| `policy` | 命中 `RoleplayComparePolicy` 等已有策略 |
| `planner` | 需要多工具组合或信息不完整 |
| `clarify` | 范围冲突无法裁决 |

---

## 8. 与现有模块的接入

| 模块 | 当前职责 | 改造 |
|---|---|---|
| `agent_intent.py` | 规则分类 + LLM prompt | 增加 `scope` 字段、新意图 `group_members`、三组示例 |
| `reply_bot.py:2791` `classify_intent_llm` | 产出原始意图 | 不变，仍作为 raw decision |
| `agent_core/intent_layer.py` | 新增 | 输出 `IntentDecision` |
| `reply_bot.py:4659` 后 | 分类后立刻进入快路径 | 插入 `resolve_intent_decision` |
| `_model_allows_fast_path` | 只看 intent | 改为看 `IntentDecision.scope` |
| `maybe_answer_whole_org` | 只检查 category | 增加 scope 守卫 |
| `dispatch_intent` | 人员/文档意图路由 | 消费裁决后的 intent |
| `answer_with_tools` / `_make_plan` | 工具规划 | 消费 `preferred_tools` |
| `agent_core/semantic.py` | `SemanticDecision` | 扩展或由 `IntentDecision` 包装，避免双语义源 |
| `agent_core/router.py` | `PolicyRouter` | 消费同一份 `IntentDecision` |
| `bot.py:112-121` | 单聊链路 | 同步插入新层 |

---

## 9. 快路径改造规则

所有快路径必须声明适用 scope：

| 快路径 | 允许 scope | 拒绝条件 |
|---|---|---|
| `whole_org` | `org` | scope 含 `group` / `dept` 或 goal 含本群 |
| `group_members` | `group` | scope 为 org/dept |
| `redpacket` | `group` | scope 为 org |
| `unspoken` | `group` | scope 为 org |
| `top_leader` | `org` | scope 为 group/dept |
| `group_owner` | `group` | scope 为 org |
| `product_link` | `external` / `org` | 问题无产品链接意图 |

伪代码原则：

```text
if decision.route == "fast_path" and decision.scope in handler.allowed_scopes:
    run handler
else:
    fall through to dispatch / planner
```

---

## 10. Badcase 走查：「群里几个人」

### 当前行为

```text
问题：群里几个人
intent = whole_org
goal   = 统计本群当前总人数
slots.category = 全员
  → _model_allows_fast_path("whole_org") = true
  → maybe_answer_whole_org()
  → 全集团 128 人
```

### 新行为

```text
问题：群里几个人
raw_intent = whole_org
goal       = 统计本群当前总人数

意图层：
  - 规则检测：问题含“群”
  - 冲突检测：goal 指向本群，但 intent=whole_org
  - scope 裁决：group
  - intent 改写：group_members
  - preferred_tools：list_group_members
  - 整群统计快路径：拒绝（scope != org）

  → _tool_list_group_members(chat_id=当前群)
  → 本群成员 2 人
```

预期回复：

```text
本群「AI 应用开发交流」，成员 2 人……
```

---

## 11. 可观测性

新增统一日志：

```text
[INTENT-LAYER] trace=xxx question="群里几个人"
  raw_intent=whole_org -> intent=group_members
  scope=group route=fast_path tools=[list_group_members]
  conflicts=["goal=本群 与 intent=whole_org 冲突"]
  rationale="问题含群范围词"
```

trace 中应记录：

- `raw_intent`
- `intent`
- `scope`
- `conflicts`
- `route`
- `preferred_tools`
- `confidence`
- `arbiter_used`：是否触发二次 LLM 仲裁

这样可以回答：

- 为什么这条问题走了某个快路径？
- 是模型错还是裁决层错？
- 工具绑定是否符合预期？

---

## 12. 测试计划

### 12.1 单元测试

新增 `tests/test_intent_layer.py`：

- `群里几个人` → `scope=group`, `intent=group_members`
- `本群有多少人` → 同上
- `全集团有多少人` → `scope=org`, `intent=whole_org`
- `研发中心有多少人` → `scope=dept`, `intent=dept_members`
- `intent=whole_org` 但 `goal=本群` → 标记冲突
- `need_clarify=true` 且冲突未解 → `route=clarify`

### 12.2 回归测试

在 `tests/test_replay.py` 加 badcase：

- 输入：`@智能小助手 群里几个人`
- 断言：
  - 不出现 `[REPLY][ORG]`
  - 调用 `_tool_list_group_members`
  - 回复包含本群成员数

### 12.3 端到端验收

- 第二群实际 @ 提问「群里几个人」
- 日志出现 `[INTENT-LAYER] ... scope=group ...`
- 回复不再是 128 人
- 原「全集团有多少人」功能不受影响

---

## 13. 分阶段落地

### Phase 1：最小闭环

- 新增 `group_members` 意图
- 新增 `scope` 字段
- 新增 `agent_core/intent_layer.py`
- 只处理 `whole_org ↔ group` 这一类冲突
- 接入 `reply_bot.py` 和 `bot.py`
- 补回归测试

验收：群里几个人正确返回本群人数。

### Phase 2：快路径全面 scope 化

- redpacket / unspoken / top_leader / group_owner 全部声明 scope
- 移除 `_model_allows_fast_path` 只看 intent 的逻辑
- 统一改为 `decision.allowed(decision.scope)`

### Phase 3：工具绑定统一

- `preferred_tools` 进入 `_intent_allowed_tools ∩ decide_planner_tools`
- 减少 planner 误选
- 复杂问题走 planner，明确问题走 fast_path

### Phase 4：语义层合并

- `IntentDecision` 与 `SemanticDecision` 合并或建立明确包含关系
- `PolicyRouter` 消费同一份决策
- 避免两条语义链并存

---

## 14. 风险与回退

| 风险 | 缓解 |
|---|---|
| 新增一层增加延迟 | 规则优先；只有冲突/低置信才调用 LLM 仲裁 |
| 意图改写过度 | 保留 `raw_intent`，所有改写写入日志，可回放 |
| 新意图影响旧测试 | 先用 `group_members` 单独试点，不全量替换 prompt |
| scope 误判 | 冲突时优先澄清，不抢答 |
| 快路径 registry 分散 | 建立统一 `FAST_PATH_SCOPES` 表 |

回退策略：

- 通过开关 `INTENT_LAYER_ENABLED=0` 关闭新层，直接回退旧链路。
- 保留 `raw_intent` 和旧 `_model_allows_fast_path` 代码路径至少一个版本周期。

---

## 15. 后续扩展

- 多轮范围继承：上一轮问「研发中心」，下一轮问「他们有多少人」时继承 `scope=dept`。
- 用户反馈闭环：用户纠正「不是全集团」时，把样本进入 eval 集。
- 意图层缓存：同问题同上下文 5 分钟缓存裁决结果。
- 权限范围： admin 与非 admin 看到不同范围数据。
- 自动评测：从 `reply_bot.out.log` 挖掘 range-conflict badcase。

---

## 16. 验收清单

- [ ] `agent_intent.py` prompt 增加 `scope` 与 `group_members`
- [ ] 新增 `agent_core/intent_layer.py`
- [ ] `reply_bot.py:4659` 后插入意图层
- [ ] `bot.py` 单聊链路同步插入
- [ ] `whole_org` 快路径增加 scope 守卫
- [ ] `群里几个人` 回归测试通过
- [ ] 全量测试通过
- [ ] 真实群验证：回复本群人数而非 128 人
- [ ] 日志可看到 `[INTENT-LAYER]` 决策过程
- [ ] `INTENT_LAYER_ENABLED=0` 可回退旧链路
