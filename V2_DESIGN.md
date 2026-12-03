# 钉钉智能小助手 V2 设计与修复文档

| 项 | 内容 |
|---|---|
| 版本 | V2（可靠性与任务闭环升级） |
| 日期 | 2026-12-03 |
| 基线 | `reply_bot.py` v2.1 实现 + 本轮已落地的 badcase 修复 |
| 目标 | 把「偶尔答对」变成「按证据完成可核验任务」 |
| 关联文档 | `AGENT_DESIGN.md` 保留为 v2.1 功能设计；本文定义 V2 的架构、修复与验收 |

---

## 1. V2 版本目标

用户在钉钉里交代一件**有条件、有上下文**的事，Agent 能自己完成，并准确交代结果。

第一版聚焦五类高频任务：

1. 构建排障
2. 查找文档
3. 查询人员
4. 条件私聊
5. 多轮追问

V2 要补的三个核心能力：

- **跨轮记住任务对象**：第二个、刚才那次、把提交也带上，指向同一个对象。
- **执行时遵守用户约束**：条件、渠道、收件人、禁止动作在写工具前逐项核对。
- **用工具回执判断是否完成**：没有成功回执就不说「已发送」。

---

## 2. 贯穿验收场景

> 用户在群里说：「查昨天最后一次失败的构建。如果是依赖问题就私聊我，别把日志发群里。」
> 随后又补一句：「把对应的提交也带上。」

| 阶段 | V2 应有行为 |
|---|---|
| 理解 | 按团队时区确定「昨天」，定位该时间段内最后一次失败的构建，保存构建号 |
| 查证 | 读取该构建日志，提取支持判断的错误片段；日志不可用时原因记为未知 |
| 接续 | 第二句话沿用已选构建号，补充关联提交 |
| 执行 | 只有证据支持「依赖问题」才发私聊；群里只反馈状态 |
| 收尾 | 私聊有成功回执才说「已发送」；超时记为投递状态未知，后续消息不触发重复投递 |

这条场景同时检验意图、上下文、工具选择、隐私和可靠性，是 V2 第一条端到端验收测试。

---

## 3. 当前问题全景

来源：`reply_bot.out.log` 真实对话 + 代码审查 + 已回放 badcase。

| 编号 | 现象 | 根因 | 当前状态 | 修复 / 方案 | 验收用例 |
|---|---|---|---|---|---|
| P01 | 「你们两个谁强，笑傲江湖分别是谁」被答成「需要先查通讯录」 | `PROFILE_RE` 把「你们两个分别是谁」当成查人；事实门禁拦截 | 已修 | 角色扮演豁免 + 确定性趣味回答 | `test_roleplay_question_is_not_person_fact` |
| P02 | 同一问题第二次命中旧缓存，复播错误拒答 | `rule-fallback` / `rate-limit` 仍读 FAQ 缓存；拒答答案被写入 | 已修 | 兜底不读不写缓存；负向答案不缓存 | `test_cache_rejects_negative_and_fallback_answers` |
| P03 | 重启后「刚刚提供的性格画像」答成「之前没给过」 | `histories` 仅内存 | 已修 | 短期问答落盘 `histories.json`，启动恢复 | `test_history_survives_restart` |
| P04 | 「最多被提及的外人」自相矛盾、漏掉陈潘 | 工具只返回 200 条样本，模型下全称结论；群成员未排除 | 已修 | 确定性统计 + 排除成员/机器人 + 强制标注抽样 | `test_outsider_ranking_excludes_members_and_marks_sample` |
| P05 | 「你放屁，陈潘不是吗」被判成联系方式查询 | 纠错型追问脱离上一轮任务 | 已修 | 纠错线索沿用上一轮问题继续统计 | `test_correction_hint_and_followup_routing` |
| P06 | 构建排障跨轮、条件私聊、回执缺失 | 缺少任务对象/约束/回执状态机 | 已实现，待灰度 | `v2_task_state.py` + `v2_build_flow.py`，四条终态 | `tests/test_v2_build_flow.py` |
| P07 | 写去重只在进程内，重启后可能重复投递 | `_WRITE_SEEN` 是内存 dict | 待做 | 持久化 outbox + reconcile | 新增故障恢复用例 |
| P08 | 工具返回人类可读文本，无抽样/截断元数据 | 工具契约缺失 | 待做 | 统一结构化返回 `{data,total,sampled,truncated,evidence_ids}` | 工具契约测试 |
| P09 | 主链路不断插入 `if` 快路径，`reply_bot.py` 超 4000 行 | 缺少策略抽象 | 待做 | TaskSpec + policy router，主文件退化成适配层 | 路由表测试 |
| P10 | 429 限流时统一吐「稍后再试」 | 无分级降级 | 部分 | 缓存、确定性 handler、模板三级降级 | 限流回放用例 |
| P11 | 「根据画像给每个人绘动漫照」只恢复上下文，未一次生成多张图 | 多图编排缺失 | 待做 | 批量图片任务 policy + 逐张回执 | 多图任务用例 |
| P12 | 「biubiubiu 之前用的什么模型」不应编造，但回答方式生硬 | 缺少「他人内部信息」标准话术 | 已明确边界，待补话术 | 固定拒答模板 + 引导问对方本人 | 固定话术用例 |
| P13 | 182 个测试多为单元/正则，端到端标注案例仅 5 条 | 评测体系偏功能回归 | 待做 | 五类各 10 条，共 50 条脱敏案例 | `evals/v1_baseline.py` |

---

## 4. V2 目标架构

### 4.1 统一中间表示 TaskSpec

所有理解结果落到同一结构，规划、门禁、执行、渲染只消费它。

```text
TaskSpec {
  intent: str                    // build_troubleshoot | document_qa | person_query | conditional_dm | followup
  object_ref: {                  // 跨轮唯一锚点
    type: build | person | doc | thread,
    id: str,
    display: str
  } | None
  constraints: {
    delivery_channel: group | dm,
    recipient: str,
    forbid_group_log: bool,
    require_evidence: bool,
    include_commits: bool
  }
  evidence_required: list[str]   // 需要哪些工具结果才能完成
  completion_condition: str      // 可判定的终态条件
  forbidden_actions: list[str]   // send_group_message / duplicate_dm / claim_without_receipt
}
```

现状：意图、槽位、goal、约束散落在 `intent`、`slots`、prompt 和正则里，才导致 P01 这类误判。

### 4.2 策略路由，收编快路径

目录目标：

```text
agent_core/
  router.py                 // 事件清洗 + 路由，不再堆业务 if
  policies/
    base.py                 // Policy: match(spec) / handle(spec)
    build_troubleshoot.py
    chat_ranking.py
    roleplay.py
    contact_info.py
    document_qa.py
    generic_llm.py
  executor.py               // 工具执行 + 证据账本
  render.py                 // 群回复 / 私聊回复统一出口
  state/
    task_store.py
    outbox.py
```

规则：

- 每个现有快路径搬成一个 policy，带 `match()` / `handle()` 和独立测试。
- `reply_bot.py` 只保留事件接入与适配，不再承载业务分支。
- 新增 badcase 必须新增 policy + golden case，禁止直接往主链路加 `if`。

### 4.3 执行器与证据账本

- 规划器产出只读工具 DAG；读工具可并行执行。
- 每次成功工具结果登记 `E1/E2/E3`，包含 `tool / source / subject / result / sampled / truncated`。
- 事实门禁与最终回答只能引用证据 ID；没有证据时走模板兜底，不允许模型补「印象分」。
- 写操作不进初始规划 DAG，单独经写网关提交。

### 4.4 工具契约

所有工具从「返回人类可读文本」升级为结构化结果：

```text
ToolResult {
  ok: bool,
  data: Any,
  total: int | None,         // 后端实际命中总数
  sampled: int | None,       // 本次返回条数
  truncated: bool,           // 是否只返回了样本
  evidence_id: str | None,
  error: str | None
}
```

强制渲染规则：

- `truncated=true` 时，答案必须写「在返回的 N 条样本里」，禁止「没有」「全群都没有」。
- 群聊统计、人员名单、日志检索类工具必须带 `sampled` / `truncated`。
- 失败、超时、拒绝结果一律不作为证据。

### 4.5 状态与记忆三层

| 层 | 内容 | 存储 | 用途 |
|---|---|---|---|
| Working memory | 当前 `(chat_id, user_id)` 最近 N 轮问答 | `histories.json`，TTL | 「刚刚」「上一轮」 |
| Episodic memory | 任务对象、构建号、投递结果、证据引用 | `v2_task_state.py`，后续迁 SQLite | 「第二个」「刚才那次」「把提交也带上」 |
| Semantic memory | 已审核长期事实 | `memory_store` SQLite | 群约定、长期偏好 |

引用解析必须落到 episode ID，不靠关键词猜。

### 4.6 写操作 Outbox 与对账

状态机：

```text
pending -> sent -> confirmed
        -> unknown -> reconcile -> confirmed / failed
        -> failed
```

要求：

- 持久化到 SQLite，不再只靠 `_WRITE_SEEN` 内存去重。
- 每次写操作生成幂等键：`chat_id + tool + recipient + object_id + purpose`。
- 超时/异常一律落 `unknown` 并锁定，后续消息不重复投递。
- 定时 reconcile 读取远端状态；只有远端确认才把 `unknown` 改为 `confirmed`。
- 这是「消息可能已发送、回执却丢失」的真正解法。

### 4.7 渲染层与事实门禁

- 群回复和私聊回复分不同 renderer，私聊正文绝不回显到群里。
- 事实门禁从单一正则升级为按 `TaskSpec.evidence_required` 检查。
- 角色扮演、闲聊、创意写作不进入人员事实门禁。
- 没有成功回执时，renderer 只能说「投递状态未知」，不能说「已发送」。

### 4.8 模型分层与降级

| 任务 | 执行者 |
|---|---|
| 意图/路由 | 小模型或规则，低延迟 |
| 规划/复杂生成 | 大模型 |
| 确定性问答、统计、角色扮演 | policy / 模板，零模型调用 |
| 429/限流 | 缓存 → 确定性 handler → 模板，三级降级 |

---

## 5. 验收场景的 V2 时序

| 步骤 | TaskSpec 关键字段 | 工具 / 门禁 | 终态 |
|---|---|---|---|
| 用户第一句 | intent=build_troubleshoot；object_ref=待查；constraints={dm, forbid_group_log, recipient=提问者} | 按团队时区算昨天；列出失败构建；取最后一次 | 保存构建号 |
| 查证 | object_ref=#N；evidence_required=[构建状态, 日志片段] | 读取日志；依赖问题正则提取片段 | E1/E2 入账；未知则记 unknown |
| 条件执行 | completion_condition=依赖问题才私聊 | 写网关核对 basis、recipient、channel、禁止动作 | SUCCESS / CONDITION_NOT_MET / INSUFFICIENT_EVIDENCE |
| 用户第二句 | followup；object_ref=#N；include_commits=true | 沿用 #N 查关联提交，不重新选构建 | E3 入账 |
| 补充投递 | 新幂等键 purpose=commits | 私聊发送 + 回执判定 | SUCCESS / DELIVERY_UNKNOWN；未知则锁定 |
| 群内反馈 | forbid_group_log=true | renderer 只输出状态 | 无日志片段、无私聊正文 |

四条必须可回放的终态路径：

1. 成功：证据支持依赖问题，私聊成功，群里只报状态。
2. 条件不成立：证据不支持依赖问题，不私聊。
3. 证据不足：日志不可用，原因记为未知，不私聊。
4. 投递超时：记为投递状态未知，后续消息不重复投递。

---

## 6. 实施路线

### 阶段 0：固化已修 badcase

**交付**：把 P01–P05、P06 全部固化为 pytest 与 golden case。

**完成条件**：

- `tests/test_chat_quality_fixes.py` 全绿。
- `tests/test_v2_build_flow.py` 四条终态全绿。
- 全量测试无新增失败。

**状态**：已完成。

### 阶段 1：建立可信 V1 基线

**交付**：

- 五类任务各 10 条真实脱敏案例，共 50 条。
- 每条标注：正确对象、必要动作、完成条件、禁止动作、dev/holdout 划分。
- 用当前版本逐条回放，得到实际完成率与失败分布。

**完成条件**：

- `evals/v1_cases.json` 达到 50 条且覆盖五类。
- `evals/baseline_report.json` 可复现，发布门槛判定逻辑不被伪造。
- 现有回归继续全绿。

**状态**：框架已建，案例待补（当前 5 条）。

### 阶段 2：TaskSpec + policy router 重构

**交付**：

- 引入 `agent_core/`，定义 `TaskSpec` 与 `Policy` 接口。
- 已实现的快路径逐个迁入 policies。
- `reply_bot.py` 只保留适配层。

**完成条件**：

- 主链路不再新增业务 `if`。
- 每个 policy 有独立测试。
- 验收场景通过 policy router 跑通。

### 阶段 3：工具契约、证据账本、Outbox

**交付**：

- 所有工具返回结构化 `ToolResult`。
- 统计类工具强制带 `sampled` / `truncated`。
- 写操作 outbox 落 SQLite，支持 reconcile。

**完成条件**：

- 「抽样当全量」类错误为 0。
- 进程重启后不会重复投递。
- 「消息可能已发送、回执丢失」路径有端到端用例。

### 阶段 4：扩展场景并灰度

**交付**：

- 把验证过的机制应用到文档、人员、私聊。
- 先用记录的工具响应离线回放，再小范围用户试用。

**完成条件**：

- 每次失败都能定位到理解、对象解析、工具执行或结果反馈。
- 每个失败都能转成一条回归案例。

---

## 7. 发布门槛

建议目标，实际提升与阶段 1 的 V1 基线比较：

- **端到端完成率**：50 条代表性任务至少完成 45 条，同时公布五类任务各自结果。
- **关键错误**：验收集中，越权执行、发错人或群、重复写入、没有回执却声称成功，四项均为 0。
- **故障恢复**：覆盖工具超时、模型限流、重复事件、服务重启；尤其验证「消息可能已发送、回执却丢失」。
- **交互成本**：统计每个成功任务的模型调用次数、首响时间、追问次数；简单问题继续走快路径。

---

## 8. 文件级改造清单

| 文件 | 改造内容 | 状态 |
|---|---|---|
| `agent_intent.py` | 角色扮演事实门禁豁免 | 已修 |
| `reply_bot.py` | 缓存准入、快路径 hook、话术模板；后续退化为适配层 | 部分完成 |
| `chat_analytics_tools.py` | 群聊被提及人确定性统计 | 已修 |
| `v2_task_state.py` | 跨轮任务状态、投递锁 | 已修 |
| `v2_build_flow.py` | 构建排障闭环、四条终态 | 已修 |
| `evals/v1_baseline.py` | 基线回放与报告 | 已修 |
| `evals/v1_cases.json` | 标注案例 | 待补至 50 条 |
| `agent_core/` | TaskSpec、policies、executor、render、state | 待建 |
| `outbox.sqlite` / 新 state 模块 | 写操作持久化与对账 | 待建 |
| `AGENT_DESIGN.md` | 保留 v2.1 功能设计，不覆盖 | 不变 |

---

## 9. 风险与回滚

- 所有大改造使用 feature flag：
  - `V2_TASK_FLOW_ENABLED`（已存在）
  - `V2_POLICY_ROUTER_ENABLED`（待建）
  - `V2_OUTBOX_ENABLED`（待建）
- 关闭 flag 即回落到当前 v2.1 链路。
- `histories.json`、`outbox.sqlite` 只存本地状态，不写入群消息，不进长期记忆。
- 已审核长期记忆继续手动审批，避免记忆投毒。
- 旧 FAQ 缓存条目在进程重启后自然清空；上线时建议重启一次。

### 已知边界

- 不编造他人模型配置；此类问题固定引导问对方本人。
- 多图生成已支持逐张生成与汇总；他人内部信息仍只给固定引导话术，不臆测。
- 429 限流受外部额度约束，工程侧只能降级，不能凭空消除。

---

## 10. 当前已完成 / 待办清单

**已完成**

- [x] V2 构建排障闭环与四条终态路径
- [x] 跨轮任务状态与用户隔离
- [x] 角色扮演误杀修复
- [x] FAQ 缓存污染修复
- [x] 短期历史落盘恢复
- [x] 群聊统计与纠错追问修复
- [x] 基线回放框架与报告
- [x] 补齐 50 条五类标注案例（规则派生骨架，真实脱敏案例仍待灰度采样替换）
- [x] 建 `agent_core/`，把快路径迁成 policies
- [x] 工具结构化契约与 `sampled/truncated` 元数据
- [x] 持久化 outbox 与 reconcile
- [x] 429 三级降级
- [x] 他人模型信息标准话术
- [x] 多图生成编排
- [x] 发布门槛判定逻辑（当前判定为未达成，因真实脱敏案例为 0）
- [x] 日志候选案例挖掘与人工审核队列
- [x] 通用证据校验器（构建号 / 提交号 / 证据引用）
- [x] 意图识别决策缓存（短 TTL，只缓存成功 LLM 决策）

**待办**

- [ ] 灰度发布：小范围用户试用，替换 50 条真实脱敏案例
- [ ] 灰度后按发布门槛做最终判定

---

## 11. 后续优化（P2）落地记录

| 优化项 | 实现 | 效果 |
|---|---|---|
| 反馈数据飞轮 | `evals/case_miner.py`：从 `[MSG]/[EVT]` 日志配对挖掘候选案例，进入 `candidates.json`；人工 `--promote` 后写入 `review_queue.json`，补齐标注才能进基线 | 失败可回流为回归案例，且不把日志原文当正确答案 |
| 通用证据校验 | `agent_core/verifier.py`：回答中的 `#构建号`、提交短哈希、`E\d+` 引用必须出现在成功工具结果中；无依据则隐去并提示 | 事实门禁从人员字段扩展到所有可核验编号 |
| 决策缓存 | `classify_intent_llm` 对相同问题 + 用户 + 上下文做 300 秒 memo，只缓存 `source=llm*` 的成功结果 | 重复问题不再重复调用意图模型；规则兜底不缓存，避免固化错误 |

---

## 12. 语义规则降级（去硬编码）

| 优化项 | 实现 | 效果 |
|---|---|---|
| 规则集中登记 | `agent_core/rules.py`：集中管理角色扮演、他人模型、多图、群聊统计、构建排障、跨轮接续等语义正则，每条标注 `prior` / `exempt`，不再散落在四个模块里 | 新增 badcase 不再复制粘贴正则；规则有归属、可被审计 |
| 语义决策层 | `agent_core/semantic.py`：`SemanticDecision` + `resolve_semantic`，主链路已有的意图结果直接转换，模型不可用时才用规则给低置信先验 | 模型决策优先，规则退到兜底位置 |
| 事实门禁降级 | `_is_person_fact_question(question, decision=...)`：模型判为人员事实就是 True，模型判为非人员事实就是 False；正则只在无模型决策时生效 | 角色扮演、群聊统计不再靠持续加豁免正则修复 |
| 策略让位 | `PolicyRouter` 把语义决策注入 ctx；角色扮演 / 他人模型 / 多图策略在模型明确判为人员事实时主动 `return None` | 避免正则误命中与模型结论冲突 |
| 意图识别前移 | `_handle_event_impl` 先做输入规整（图片描述）和 `classify_intent_llm()`，再进入产品链接、群主、策略路由、复合指令、Jenkins、统计类等语义快路径 | 「用户这句话是什么意思」先由模型判断，规则不再抢跑 |
| 规则快路径门控 | `_model_allows_fast_path()`：模型意图可用时，只有匹配允许集合的快路径才执行；模型不可用（限流/兜底）时才回退正则 | 保留降级能力，同时避免模型判成闲聊/人员/联网后被旧规则硬接管 |
| 策略模型裁决扩展 | 五个 Policy 全部用 `_model_disagrees()` 检查模型意图；不再只否决人员事实，V2 构建和群聊统计也必须语义一致才命中 | 策略只承担确定性执行，语义选择交给模型 |
| 规则不再覆盖模型 | `classify_intent_llm()` 删除事后 `rule-override` / 强制 contact / 强制 web；显式线索只作为模型输入提示 | 避免「模型已经理解，但被旧规则改回去」 |
| 场景化回答模型生成 | 角色扮演不再写死笑傲江湖/五代十国答案；`roleplay` 命名链读取用户设定后临场生成，失败才用场景无关兜底 | 灵活问题不再被固定话术限制 |

保留原则：安全不变量（权限、回执、幂等、隐私、证据门禁、参数校验）仍写死在代码里，不交给模型；只有「用户这句话是什么意思」这一类判断改为模型优先。

---

## 13. Harness 工程优化（结合《拆解四个开源 AGENT，看看 HARNESS 到底做了什么》）

| 文章要点 | 本项目落地 | 效果 |
|---|---|---|
| Context Engineering：历史压缩，保留约束/对象/未决项 | `agent_core/context.py`：`compact_history()` 近期原文保真，较早内容只提取约束、构建号、证据 ID、失败/超时等显著行；`_recent_context` 已接入 | 长会话不再把全部原文塞进 prompt，关键约束不丢 |
| 工具结果裁剪 | `prune_tool_result()` 去掉工具元信息行、重复行，过长时保留首尾并标注「已裁剪」；`_observations_block` 已接入 | 降低无关token，减少污染模型判断 |
| 运行时干预 | `agent_core/constraints.py`：`ConstraintStore` 从用户消息提取「别发群/只发我/保持原样」等明确约束，按 `(chat,user)` TTL 保存，注入 `intent_hint` | 用户后续补充的限制会持续影响规划，不靠模型临时记忆 |
| Skills 渐进披露 | `agent_core/skills.py`：五个 policy 登记为技能（名称、意图、描述），路由初始化时注册，可 `brief()` 输出摘要 | 技能有元数据，为后续按需加载与审计打基础 |
| 模型/Harness 职责边界 | 模型负责语义判断；权限、回执、幂等、隐私、证据门禁仍由确定性代码保证 | 延续 V2 核心原则 |

暂不引入：Code Mode/动态代码执行（需要沙箱，收益不匹配）、多智能体拆分（当前单 Loop + policy 已够用）、Heartbeat 主动通知（当前是群聊请求驱动场景）。

---

## 14. LangChain / LangGraph 增量桥接

| 项 | 落地内容 |
|---|---|
| 桥接层 | `langchain_bridge/`：`config.py` 全局/按链/按图开关，`llm.py` 统一 `ChatPromptTemplate + ChatOpenAI + StrOutputParser`，`chains.py` 命名链，`callbacks.py` trace 回调，`tools.py` 只读工具，`retrievers.py` 检索适配，`checkpoint.py` / `graphs.py` LangGraph 状态流 |
| 调用点 | `reply_bot.py` 的 `route / clarify / roleplay / tool_choice / planner / answer / intent / rewrite / taxonomy / vision` 改为 `_langchain_text()` 优先；链未开启或异常时原样回落 `AsyncOpenAI` |
| 写边界 | LangChain 只接管模型调用与编排；写网关、outbox、权限、证据门禁、V2 任务状态机保持原实现。`StructuredTool` 只暴露只读工具 |
| LangGraph | `v2_build` 图在 `LANGGRAPH_FLOWS=v2_build` 时启用；修复追问轮误重跑 start 节点的问题；图异常回落原 `start_build_task` / `followup_build_task` |
| 可观测性 | `LANGCHAIN_TRACING=true` 时把链名、调用次数、token 写入现有 `request_trace`；默认不启用 LangSmith，不外发数据 |
| 验证 | `tests/test_langchain_bridge.py` 11 项；全量 `225 passed, 21 skipped`；黄金集 `21/21`；标注回放 `50/50`；一键回滚复验通过 |
| 未做 | 真实模型逐链灰度 p95 A/B、影子模式差异审计、提示词文件化与哈希基线；发布门槛仍受"真实脱敏案例不足"约束 |

详细方案与验收表见 `LANGCHAIN_MIGRATION.md`。
