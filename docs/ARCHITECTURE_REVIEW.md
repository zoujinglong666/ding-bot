# 架构诊断与分层重构路线图

> 日期：2026-12-22　范围：`app/` 全链路（意图 / 路由 / 执行 / 覆盖 / 发送）
> 目标：回答"为什么感觉不够智能、写了太多规则"，并给出可落地、可回滚的分层重构方案。
> 结论先行：**不是要删硬编码，而是把判断放对层——语义归模型、可靠性归确定性，二者不重叠。**
>
> **实施记录（2026-12-22，同日）**：P1 / P2 / P4 / P3 / P2 续（双写期）已落地并全量回归通过；
> reply_bot 拆分与「删掉 tag 枚举」的切换仍未做。
> 2026-12-23 补：P2 续切换**已做验收**（真实意图模型 750 次调用），结论是**暂不切**，
> 详见文末「§7 实施记录」。
> 详见文末「§7 实施记录」——其中修正了本文 §2 附注里关于「空 intent」根因的一处误判。

---

## 0. 一句话诊断

系统并不"笨"。问题是**同一件事（意图是什么、缺不缺槽位、该不该反问）同时存在两套裁决**：模型说一套、工程规则再说一套，工程规则经常覆盖模型且更差。再叠加"一个能力被 6+ 张手写注册表横向切碎"，就表现出"到处是写死的规则"。

这与 `AGENTS.md` 开头的判断一致：*过去的 bug 不是缺某个判断，而是判断散落在几十个地方且互相不知道。* 只是这条债到今天仍主要在**语义层**没有清干净。

---

## 1. 现状量化（客观事实）

| 维度 | 现状 |
|---|---|
| 巨型单文件 | `app/runtime/reply_bot.py` **10039 行 / ~521KB**（六阶段已抽出，但仍最大） |
| 意图层体量 | `app/intent/agent_intent.py` **1248 行**，56 处 `re.*`，其中约 15 条 `re.compile` 承载人员/岗位/汇报线/部门/关系/子问题的**结构识别** |
| 意图标签 | 日志中实际出现 **24 种 intent**，同一批意图由 **6+ 张表**共同维护（见 §2 病灶 B） |
| 门禁硬判定 | `intent_contract.infer_missing_slots` 硬判缺槽；`decide_gate` 把「`missingSlots` 非空 ⇒ clarify」写成**对全部意图**的硬不变量 |
| 日志症状 | 近 13 天 365 回合：意图空 **49 条(13%)**；general 低置信即反问；chitchat 平均 **22.9s** / 最大 101s；multi_task 平均 **41.6s** |

结论：规则多 ≠ 都是词表补丁。真正的问题是**这些判断分散在错误的层**，且互相叠加。

---

## 2. 根因：判断放错了层（三个真实病灶）

### 病灶 A｜语义判断被工程规则二次覆盖（最伤"智能感"）
- 事实链：`casual_chat.persona_target` 只读 slots、不读问题文本 → `intent_contract.infer_missing_slots` 硬判"缺 target_ref" → `decide_gate`（`missingSlots` 非空）强制 clarify → 「陈潘这个人你觉得怎么样 给他打分」被反问「请补充：具体人名」。
- 本质：**模型其实已经"理解"了，工程又用一条更差的规则重判一次并覆盖它。**

### 病灶 B｜能力被"意图标签 + 多张表"横切
新增一个能力，要同时改：
- `INTENT_ROUTES`（`reply_bot.py:6652`）
- `INTENT_TOOLS`（`intent_layer.py:64`）
- `FAST_PATHS`（`fast_path.py:96`）
- `INTENT_DEFINITIONS`（`intent_contract.py:33`）
- `ANSWER_COMPLETE_INTENTS`（覆盖校验白名单）
- `INTENT_HANDLERS`（HandlerRegistry）

同一批意图被 6 处各维护一半，**天然漂移**。这是"规则多"的结构性来源，比正则本身更值得处理。

### 病灶 C｜快路径与模型意图抢答，需要"防抢答"规则
`fast_path` 本为延迟优化，但它和模型意图并行存在，于是不得不加 `model_allows_fast_path(untrusted=deny/scope…)` 这类门禁去防抢答——**"防抢答"本身又成了新硬编码**。

### 附：观测缺口放大"不智能"的体感
13% 的空 intent 并非没识别，而是**快路径/pending 分支没回写 `trace.intent`**；再叠加 22s+ 的延迟，用户体感就是"又慢又听不懂"。

> **⚠️ 2026-12-22 修正（实施期取证）**：上面这句的**根因判错了**。
> 查 `agent_logs.sqlite`（365 回合，49 条空 intent = 13.4%）逐条比对 `journal_events` 后，
> 真实分布是：
> - **22 条**：意图阶段确实裁决了（`intent.decided` 有值，如 `speaker_stats`/`role_members`），
>   但这些回合的 trace 是 12-09～12-15 的旧数据——`reply_bot._trace_intent`
>   已在 12-16 修好（见 AGENTS.md §6「trace.intent 只记模型原始意图」那条收敛）。
> - **9 条（12-21，最新）**：全部是**准入阶段的确定性出口**——禅道 bug 修复、GitLab MR、
>   代聊开关、隐私拒答、路由耗尽。这些回合**根本不会进入意图阶段**，所以从来没有过意图；
>   `trace.intent` 为空是**如实记录**，不是漏写。
> - 其余是 12-16 之前的旧数据（当日空值率 22%，12-17 与 12-22 为 0%）。
>
> 结论：**不是"没回写"，而是"这一回合压根没有意图"**。可观测性要补的不是回写，
> 而是「这条回合由谁处理」的出口标签（见 §7 的 P4）。

---

## 3. 目标架构：三层信任分层

| 层 | 谁说了算 | 放什么 | 禁止 |
|---|---|---|---|
| **语义层** | 模型独占 | 意图、槽位、子问题、要不要反问、answer_type | 工程不许用正则/规则兜底去"猜语义"；缺就如实缺 |
| **确定性层** | 工程独占、少而集中 | 写确认(I6)、证据门禁(I4)、覆盖校验(I2)、权限/限流/安全 | 不许散落到语义层/handler |
| **编排层** | 极薄 | 取事件 → 走阶段 → 发送 | 不做任何业务判断 |

**一条判定规则**：这件事答错会不会造成 *事实造假 / 隐私 / 越权 / 资损*？
- 会 → 归确定性层（硬规则、必可靠）
- 不会 → 归语义层（交模型，别拦）

现在的病是：**语义层塞了大量工程规则，确定性层又散落各处**。目标正好反过来。

---

## 4. 重构路线图（分阶段，每阶段独立可回滚）

> 原则：一次只动一层；每步先有失败用例/基线；用 `replay diff` 保证行为等价；不做大重写。

### P1｜澄清权归还模型（性价比最高，先做样板）
- **目标**：删除 `infer_missing_slots` 对语义的硬判；clarify 只由模型 `need_clarify` 决定，工程只保留"写操作缺参数/高风险"的安全校验。
- **改动点**：`intent_contract.infer_missing_slots` / `decide_gate`（`missingSlots` 强制 clarify 收窄为仅高风险/写意图）；`persona_target` 的文本兜底改由证据层处理或移除。
- **验证**：日志回放 3 条真实 case（陈潘打分 / 公司人员姓氏 / 百家姓第1第3）；`answer_eval` 反问率下降、`abstain_accuracy` 不降。
- **风险**：低风险意图"乱答"变多 → 边界用"答错无事实风险"界定，且 I4 证据门禁仍在（无据仍说查不到）。
- **⚠️ 契约影响**：`decide_gate` 的「missing ⇒ clarify」全局不变量与属性测试 `test_gate_is_total_and_monotonic`、`test_chitchat_persona_requires_target` 会冲突，需同步重新界定（区分"安全必填"与"语义可选"）——**这部分改测试需你明确同意**。

### P2｜意图标签 → 能力选择
- **目标**：模型直接输出"要用的能力/工具 + 参数"，弱化 24 个 tag 枚举；tag 仅留作观测。
- **改动点**：`INTENT_TOOLS` + `INTENT_ROUTES` + `dispatch` 合并为**能力注册表**（工具即能力）；`INTENT_DEFINITIONS` 缩减为"是否需要确认 / 证据 / 覆盖"元数据。
- **验证**：影子日志对比"旧 tag 路由"与"新能力路由"一致率；`answer_eval pass_rate` 单调不降。
- **风险**：迁移期双写 → 用影子对比保证等价后再切。
- **进度**：注册表合并已落地（P2）；「模型直接输出能力」已落地**双写期**（P2 续）：模型同时给 `capability` 与 `intent`，路由以能力为准、tag 退为观测，`cap_mismatch` 就是切换依据。**删 tag 枚举的切换步骤未做**（需要真实流量样本）。

### P3｜fast_path 只执行、不裁决
- **目标**：快路径退回纯工具执行；是否命中由模型给出的 plan 决定，不再独立 embedding/正则裁决意图。
- **改动点**：`model_allows_fast_path` 的 untrusted/scope 判断收敛到"执行层按 plan 调度"。
- **验证**：P95 延迟不升；误抢答 case（红包 / 谁发言最多）零回归。
- **风险**：快路径命中率可能降 → 用延迟预算衡量，不为省规则牺牲延迟。
- **进度**：已落地——handler 内部的正则/槽位二次裁决全部上移到 `app/agent_core/fast_path_guards.py`，
  唯一调用点是 `model_allows_fast_path`；handler 只剩「怎么执行」。见 §7。

### P4｜巨型文件拆分 + 观测补齐
- **目标**：`reply_bot.py` 继续下沉到 `agent_core/pipeline/`；`trace.intent` 全路径回写，消除 13% 空值。
- **改动点**：`_trace_intent` 覆盖快路径/pending；reply_bot 按阶段迁移。
- **验证**：空 intent 率 → 0；`test_pipeline_phases.py` 守卫绿。
- **风险**：纯结构性 → 用 `replay diff` 零阻断迁移。

---

## 5. 不要做什么（防走偏）

- **不要**为了"智能"删掉 I4 证据门禁、I6 写确认、I2 覆盖校验、权限/限流——它们是"必须可靠"，不是"不智能"。
- **不要**再用"给某个 case 再加一条规则"去修——这正是当前债的来源。
- **不要**一次性大重写 `reply_bot.py`（AGENTS 明令禁止）。
- **不要**把修复藏进 prompt（无代码约束的 prompt 改动一律视为无效）。

---

## 6. 如何衡量"变智能了"（唯一 KPI）

`evals/answer_eval.py`：
`forbidden_rate = 0`、`fact_hit_rate ≥ 0.95`、`coverage_rate ≥ 0.95`、`abstain_accuracy ≥ 0.90`、`pass_rate` 单调不降。

辅助过程指标：**反问率↓、意图空值率↓、P95 延迟↓**。

---

## 7. 实施记录（2026-12-22）

> 本节记录当天实际落地的东西：改了什么、判断上移到了哪里、怎么证明没改坏。
> 每个阶段都遵守 AGENTS.md 的规矩：先有黄金用例、一次只动一层、跑全量。

### P1｜澄清权归还模型（已落地）

| 项 | 内容 |
|---|---|
| 判断归属 | 语义/确定性的分界线落在 **能力注册表**（`capabilities.safety_critical`）：「答错会不会造成事实造假/隐私/越权/资损」→ 会＝工程守必填槽位，不会＝澄清权归模型 |
| 代码侧 | `intent_contract.infer_missing_slots` 不再给低风险意图硬判缺槽；`decide_gate` 的「缺槽⇒澄清」收窄为仅安全关键意图（写操作/导出/发送）；顺带删掉 `chitchat+画像 ⇒ 缺 target_ref` 这条硬判与 `_SLOT_HINTS` 里已无人使用的 `target_ref` 人名词表 |
| 明确不做 | 没有新增任何正则/关键词补丁；`persona_target` 仍只读结构化槽位（`maybe_answer_person_profile` 的「不用正则从问题里抠人名」保持不变） |
| 测试重界定 | `test_chitchat_persona_requires_target` 改为断言新边界；属性测试 `test_gate_is_total_and_monotonic` 改为「安全关键意图：缺槽⇒澄清」+「低风险意图：缺槽不改变门禁结论」+「模型要澄清必须照常澄清」（经用户明确同意） |
| 黄金用例 | `p1_clarify_authority_model`（tests/run_verified.py） |
| 效果 | 「陈潘这个人你觉得怎么样 给他打个分」不再被反问「请补充：具体人名」；请假/导出/发送类缺槽仍然强制澄清 |

### P2｜能力注册表（已落地，结构等价）

新增 `app/agent_core/capabilities.py`：一个能力 = 工具集合 + 确定性 handler 路由 + 可靠性元数据
（risk / required_slots / allowed_modes / coverage / fast_paths / fast_answer），**32 个能力只在这里登记一次**。

原先 6 张表全部降级为派生视图：

| 原表 | 现在的来源 |
|---|---|
| `INTENT_ROUTES`（reply_bot） | `CAPABILITIES` 中带 `route` 的条目（handler 实现仍在 reply_bot 自注册） |
| `INTENT_TOOLS`（intent_layer） | `capabilities.tools_by_capability()` |
| `FAST_PATHS`（fast_path） | 路径策略（scope/untrusted/pattern）留在 fast_path.py；「哪些能力能触发它」来自 `capabilities.fast_path_intents()` |
| `INTENT_DEFINITIONS`（intent_contract） | 行为元数据来自注册表；说明与正例来自提示词示例表（`intent_exemplars`），**不再各留一份** |
| `ANSWER_COMPLETE_INTENTS`（coverage） | `capabilities.enforced_coverage_capabilities()` |
| `INTENT_HANDLERS`（HandlerRegistry） | 仍是 handler 的自注册表；注册表校验反向检查「注册了 handler 却没挂路由」 |

- 启动期 `reply_bot.validate_registries()` 增加四表一致性断言（注册表↔提示词示例表↔工具注册表↔handler 注册表），
  漏写就在启动时失败。首轮迁移正是靠这条断言抓到 `contact_info`/`dept_members` 漏写 `route`。
- 顺带删掉一条死数据：`pipeline_log` 的 `build_troubleshoot`（意图名在 `_coerce_intent_name` 阶段必被归一，
  快路径门禁永远看不到它）。
- 黄金用例 `p2_capability_registry_equivalence`：冻结重构前 6 张表的取值逐项比对，证明**合表不改行为**。
- **未做**：文档里「模型直接输出要用的能力/工具、弱化 24 个 tag 枚举」那一步还没做——
  目前模型仍输出意图标签，标签只是选能力的入口；真正的"能力直出"要改提示词与解析，属于下一步。

### P3｜快路径只执行、不裁决（已落地）

快路径 handler 内部原来各自带着一份「要不要执行」的正则/槽位二次裁决
（`TOP_LEADER_Q_RE`、助理/副职排除、`if not slots`、群主 target 比对、
`slots.category`、`_is_build_request` / `requested_build_branches`、
`_is_log_question` / `_is_status_question`、产品链接关键词）。
判断散落在 N 个 handler 里 = 同一个问题改一处漏一处。

| 项 | 内容 |
|---|---|
| 判断归属 | 新增 `app/agent_core/fast_path_guards.py`：每条快路径一条 guard，**唯一调用点**是 `fast_path.model_allows_fast_path`；`FastPathSpec` 新增 `guard` 字段，门禁按「来源 → 意图/范围 → guard」顺序统一裁决 |
| 搬迁而非删除 | 判据**原样搬进 guard**，条件与位置保持等价；handler 里对应的 `return None` 全部删掉，只留「怎么执行」（取哪条分支、查哪个职务、按哪个时间口径统计） |
| 引用块口径 | `strip_quoted` / `ask_text` 的唯一定义上移到 `app/agent_core/common/text.py`（门禁层要用，又不引 app.intent 造成循环依赖）；`agent_intent` 改为转出，外部 import 路径不变 |
| 拆分一条快路径 | `pipeline_log` 内部同时判「日志问法」和「状态问法」，拆成 `pipeline_log` / `pipeline_status` 两条（各自一条门禁）；`pipeline_status` 在能力注册表里归属 `action` / `general` |
| 明确不做 | 没有新增任何关键词补丁；`product_link` 的写分支（admin + URL）仍由 `validate_write_action` 裁决，URL 本身是执行参数不是准入条件 |
| 门禁语义变化 | 门禁现在会问「这条快路径有没有执行条件」：红包/全集团/一把手没有结构化槽位 → 门禁直接拒（原来 handler 内部 return None，最终行为一致）；构建必须是真正的构建命令（原来 `触发一次构建` 能进门禁但 handler 拒，最终行为一致） |
| 黄金用例 | `p3_fast_path_gate_owns_judgement`：①把搬迁前的判据冻结成影子裁决，与新门禁逐项比对（等价性）；②断言 handler 源码里不再出现被搬迁的判据（收敛性）；③断言 `guard_*` 只挂在 fast_path 注册表上、别处不许 import/call（唯一调用点） |

### P2 续｜模型直接输出能力（已落地，双写期）

| 项 | 内容 |
|---|---|
| 判断归属 | `capabilities.resolve_capability`：只有**登记在册**的能力才允许进入路由；未登记能力一律丢弃并记冲突，不凭名字猜 |
| 提示词 | 输出 schema 增加 `capability` 字段 + 规则 20；`<intents>` 段加一句「每个名字同时是能力名」；提示词 7477 → 7626 字符（体积上限 7550 → 7700，并在用例里写明放宽原因） |
| 解析 | `agent_intent._normalize_intent_result`：已登记能力 → 以能力为准路由，原意图标签留在 `intent_raw`；未登记能力 → 丢弃 + `capability_conflict`；模型没给能力 → 行为与从前完全一致 |
| 观测 | 影子日志 `[INTENT-SHADOW]` 增加 `cap` / `cap_mismatch` / `cap_conflict`；trace 增加 `capability` / `capability_mismatch`；`turn.completed` 载荷同步 |
| 双写语义 | 本轮**保留**提示词里的 32 个 tag 枚举，模型同时给出 `capability` 与 `intent`；路由以能力为准，tag 退为观测。两者不一致的量（`cap_mismatch`）就是「能不能删掉 tag 枚举」的判断依据 |
| 黄金用例 | `p2_capability_direct_output`：已登记能力覆盖标签 / 未登记能力被丢弃 / 没给能力行为不变 / 提示词留有字段与规则 / 影子日志与 trace 留有观测 |

### P2 续切换验收（2026-12-23，已跑，结论：**暂不切**）

问题：提示词里那 32 个 tag 枚举能不能退场——模型直接点名「要用的能力」，路由由能力决定？

**实验**（`evals/capability_cutover_eval.py`，可复跑；对真实意图模型 Qwen3-8B 实跑）：
两版提示词共用同一套动态装配（工具目录 / 规则初判 / 相似标注示例），只改静态段——
A 版＝双写（模型同时给 `intent` 与 `capability`，路由以 capability 为准），
B 版＝切换候选（`<intents>` 改 `<capabilities>`，顶层只输出 `capability`）。
样本：带标注问法 195 条（`intent_exemplars`，有 ground truth）+ 生产真实入站问题 180 条
（`console_logs` 近 14 天，去重、剔除已脱敏私聊）。

| 判据（跑之前定好，不事后挪门槛） | labeled 195 | traffic 180 | 结论 |
|---|---|---|---|
| C1 能力有效率 ≥ 99% | 100% | 100% | 通过 |
| C2 能力/标签一致率 ≥ 98%（双写期） | 100% | 100% | 通过 |
| C3 两版路由一致率 ≥ 98% | 99.0%（现状）/ 99.5%（描述能力化后） | 92.2%（现状）/ 94.4%（描述能力化后） | **未通过** |
| C4 准确率降幅 ≤ 1pp | −1.03pp（现状）/ +0.51pp（描述能力化后） | 无 ground truth | 描述能力化后通过 |
| C5 `answer_eval` pass_rate 不降 | 未跑 | 未跑 | 待补 |

**数据要点**：
- **能力通道完全可靠**：4 轮共 750 次模型调用，capability 给出率 99.5–100%，全部是已登记能力，
  零冲突；双写期 capability 与标签 **375/375 完全一致** → 「模型点不准能力 / 两条裁决打架」这个风险
  在真实流量上不存在，`cap_mismatch` 实测为 0。
- **但去掉标签输出会改 5–8% 的真实流量路由**（现状 14/180，描述能力化后 10/180），分歧集中在
  `chitchat ↔ general` 这对兜底桶和「该用哪个具体能力」的边界上：
  - 变好 ~4 条（`general → web_search` 的足彩/景点问答、`chitchat → action` 的「定时每天 1w 句话」、
    `document_qa → document_send` 的「找到发我」、公司名查询不再当成查人）；
  - 变差 ~4 条（吐槽 / 谜语 / 「模型又挂了」这类从 `chitchat` 漂到 `general`）；
  - 其余是 `general ↔ web_search` 这类**等价变化**（general 的工具白名单本就含 search_web，都走规划器）。
- **根因**：能力目录的描述是按**标签语义**写的（「知识类问答」＝请求属于哪一类），
  不是按**能力语义**写的（这个能力能做什么）。双写时标签充当语义锚，能力直出时模型就漂。
  把 knowledge / general 两条改成能力语义后：labeled 一致率 98.97% → 99.49%、
  准确率差 −1.03pp → +0.51pp，traffic 分歧 14 → 10 条。

**结论：暂不切，保留双写。** 理由不是「模型给不出能力」（这条已被 750 次调用证伪），而是：
1. 标签已经在做观测（路由依据是 capability），双写**零成本**——模型 375/375 给出一致的两个答案，
   不存在「维护两份」的心智负担；
2. 双写正是我们能发现这些漂移的**信号源**（`cap_mismatch`），切掉就没有对照了；
3. 去掉标签输出在兜底桶上有 ~2% 的实质退化，而 C5（答复质量）尚未验证。

**要切的话，剩下的活**（按顺序）：
1. 把能力目录的描述全面**能力化**（本次已验证 knowledge / general 两条有效；其余能力按分歧样本逐条补，
   每改一条用本验收回归）；
2. 判据换掉：**「答复质量不劣」**（`answer_eval` pass_rate + 人工复核分歧样本的答复）才是目标，
   「路由一致率」只作观察指标——能力直出的目的就是让路由更具体，强行要求一致等于要求模型继续当分类器；
3. 灰度上线：解析层已具备「模型没给能力 → 规则兜底 + 显式弃权」的分支，提示词可一键切回双写。

### P4｜观测补齐（已落地，回复 bot 拆分未做）

- 新增 `reply_bot._trace_exit_intent`：回合在意图阶段之前结束时，用**已算好的结构化事实**
  （阶段裁决 tag / 内容语义 command / 裁决 reason）补一个 `exit:` 前缀的标签；
  归属点在 `_run_stage`（唯一知道「回合在哪个出口结束」的地方），模型给出的意图永远优先、不会被覆盖。
- `trace.intent_source` 记录来源（模型 / 向量 / 阶段出口），写进 `turn.completed` 事件载荷。
- 黄金用例 `p4_trace_intent_never_empty` + pytest `TestTraceIntentCoverage`。
- **未做**：`reply_bot.py`（9150 行）继续下沉到 `agent_core/pipeline/`。

### P5｜时间范围只有一个归属点（2026-12-23，线上缺陷修复）

**症状**：用户问「我最近有什么日程」，bot 答「今天（2026年12月23日）没有日程安排。需要我帮你查明天或本周其他日期的日程吗？」。

**取证**（trace `t335e94f9`）：

```
[INTENT]  source=llm intent=calendar slots={'time': '最近', ...}
[TOOL]    search_calendar 丢弃未声明参数（模型幻觉）: ['time']   ← 时间语义在这一步被丢掉
[TOOL]    search_calendar -> 2026-12-23没有日程安排             ← 工具默认只查今天
```

**根因不是关键词写漏，而是「用户的时间说法 → 具体日期区间」这个判断没有归属层**：
换算散在三处且口径不一致——工具实现里的分支（`today`/`tomorrow`/`后天`）、
提示词里的参数说明（`PLANNER_TOOL_HINTS['search_calendar']` 只写「参数 days」）、
契约 desc（「查询日程（today/tomorrow/YYYY-MM-DD）」）。契约只声明 `date`/`days`，
模型写的 `time=最近` 在契约校验点被当幻觉丢掉，工具按默认口径只查今天 → 用户要的区间被**静默窄化**（漏答，违反 I2）。

**改动（判断上移，不加关键词补丁）**：

| 层 | 改动 | 归属点 |
|---|---|---|
| 时间归一 | 新增 `app/agent_core/time_range.py`：`resolve`（时间措辞→区间，「最近」= 今天起 7 天，含今天与明天）/ `day_offset`（单日锚点） | 唯一实现 |
| 契约 | `search_calendar` 声明 `time` 参数，并用 `params.time.slot` 绑定意图槽位；desc 写清 date/days/time 语义 | 参数口径唯一声明处 |
| 装配 | `ToolRegistry.fill_slot_params`：契约声明了 slot 的参数，调用方没给就用意图槽位补上 | 契约点（覆盖计划与 ReAct 两条链路） |
| 工具 | `_tool_search_calendar` 只调 `time_range.resolve`，删除本地日期解析分支 | 只执行，不裁决 |
| 收敛 | 群发言统计 / 谁没发言 / 红包统计 三处日期词表 → `time_range.day_offset`；`PLANNER_TOOL_HINTS` 的 search_calendar 参数副本删除 | 同类判断少一处 |
| 词表 | `query_fragments._TIME_RE` 补 `明天/明日/后天/近期`；`merge_into_slots` 对所有意图补 time 片段 | 槽位词表唯一出处 |

**口径**：「最近」= 今天起 7 天（含今天与明天）；区间措辞自带窗口，**不被更小的 days 静默收窄**；
单日措辞可叠加显式 days；跨度超过单次查询上限（14 天）时工具输出会写明「只查了前 N 天」，不把「没查到」说成「没有」。

**验证**：黄金用例 `calendar_time_range_owner`（唯一归属 + 契约完整 + 槽位补位 + 端到端区间 + 收敛性）；
`count_speakers_day_offset` 改指向新归属点（行为等价）。

### P6 / P7｜遗留正则与词表清理（2026-12-23，技术债）

先做了全仓 AST 审计：含中文的模块级词表/正则共 **65 处 / 20 文件**，按「它在判断什么」分三类：

| 类别 | 处置 | 落地 |
|---|---|---|
| A 协议与格式解析（表单、固定命令、字段行） | **必须留** | 请假表单、禅道命令、审批动作、提醒取消、字段行解析 |
| B 领域受控词表（时间措辞、机器人后缀、群主别名、高管 criteria） | 允许，但要**唯一定义处** | P6/P7 已归一 |
| C 规则层拍板语义的（猜题型、枚举性别、范围词、泛词） | **属遗留，要迁到模型** | 仍待办，见 AGENTS.md §6 |

**P6（零行为变更）**：清掉零引用死代码 `_RELATION_RE3` / `CASUAL_SYSTEM_PROMPT` / `FEEDBACK_TAGS`；
「代聊开关」命令正则只保留内容语义层一份（原 reply_bot 那份删除）；「组织后缀」表只保留
`query_fragments.ORG_SUFFIX_RE` 一份。

**P7（词表归一，行为逐字等价）**：同一套「泛词 / 角色 / 高管 / 人名排除」词原来在 7 个文件各写一份，
现收敛到三个归属点：

| 判断 | 唯一出处 | 迁移的调用点 |
|---|---|---|
| 泛词 / 人名排除 / 角色 / 高管 / 一把手 / 副职 / 泛称谓 / 高管口径词表 | `app/agent_core/common/words.py`（只放词，调用方自行 `re.compile`） | `agent_intent`、`chat_analytics_tools`、`content_semantics`、`fast_path_guards`、`delivery/render`、`reply_bot` |
| 「字段名: 值」断言行解析 | `app/agent_core/common/text.py::iter_claims`（原 memory_guard 与 tool_evidence 两份 `_CLAIM_RE`，字段集/取值范围/冒号口径不同，改由参数表达） | `memory_guard`、`tool_evidence` |
| 时间措辞 | `app/agent_core/time_range.py`（新增 `SLOT_TIME_WORDS` 供宿槽归一抽 `slots.time`） | `query_fragments`、`content_semantics` |

**等价性怎么证明的**（不是「看着一样」）：

1. 黄金用例 `lexicon_single_source`：迁移前的词表**逐字冻结**在用例里（泛词 46 词、人名停用词 63 词、
   人名排除 24 词、高管口径 3 张表、时间措辞 16 词），迁移后必须**逐字相等**；再对
   人名判定、字段断言解析、7 条迁移正则做**旧实现 vs 新实现逐条对照**（命中位置与命中文本都要相同）；
   最后 AST 扫描——旧副本（`_SEARCH_STOPWORDS`/`_NAME_STOPWORDS`/`_BAD_NAME_CHARS`/`GENERIC_PERSON_WORDS`/
   `_CLAIM_RE`/`TITLE_CLASS_RE`）不得复活，单一出处里的词表不得在别处分家。
2. 回放差分：P1 夹具 34 回合，改动前/改动后两次回放逐条比对，**发送文本、工具调用、异常完全一致**
   （仅 `duration_ms` 抖动）；对基线的 `request_drift` 警告在 HEAD 上同样存在（录音早于 12-21 提示词改动），与本次无关。
3. 全量回归：unit 250 例全 PASS、pytest 1147 passed、三个 eval（提示词基线 / 意图坏例 / 答复自测）全绿。

**明确没清、也没法直接清的**（避免掏空兜底路径）：

- `query_fragments._ASK_LIST_RE` / `_ASK_COUNT_RE`（按措辞猜题型）、`_GENDER_RE`（男/女枚举）：
  它们是**模型失败/超时时规则层兜底口径**，也是提示词素材。直接删会让模型挂掉时「有几个人」这类问题
  直接失答。正确处置是等「模型 `answer_shape` / `slots.gender`」那条切换真正落地、兜底路径确认不再需要时再删。
- `query_fragments._ORG_NOISE_RE`（范围/泛词剔除）：同属「规则层拍板语义」，迁到模型 `scope`/`target_name` 时一起处理。
- `fast_path_guards` 的 4 条 guard 判据（`is_log_question` 的示例相似度等）：属 AGENTS.md §6「P3 续」，
  需要模型槽位支持才能把判据从工程侧拿掉，本轮只做了**词表归一**（一把手/副职判据改读 `words.py`），没动判断归属。
- `agent_intent._GUARD_FILTER_WORDS`（子问题是否凭空多出筛选词）：判断归属在覆盖阶段，属跨层重构，另批做。

### P8｜把「没清掉的」逐项查清并修掉（2026-12-23）

上一轮（P6/P7）留了 5 项「明确没清」的清单。这一轮按 AGENTS.md 的规矩，一项一个不变量、
一个独立提交，逐项查清**到底该归哪一层**，而不是照着清单直接删。

| 项 | 查清后的结论 | 处置 |
|---|---|---|
| `tests/properties` 两条 AST 守卫失败 | 守卫只写在 `--ignore=tests/properties` 目录里 → **标准回归根本跑不到**，两条在 HEAD 上就已失败（长时段导出自建后台任务、8 处 `zip` 未声明 `strict`） | 修代码 + 把扫描实现抽到 `tests/ast_guards.py`（唯一一份）+ 黄金用例 `ast_invariants_enforced` 接进标准回归 |
| `_GUARD_FILTER_WORDS`（子问题编造筛选词） | 归属点**不是覆盖层**：multi_task 升级（intent_layer）也消费同一份子问题清单，且发生在覆盖阶段**之前**；放覆盖层的话，被编造的子问题会先变成一个独立待答任务，答复里就会出现用户从没提过的条件 | 归**意图契约层**（`intent_contract.invents_filter` / `quotes_only`），意图层删本地副本；黄金用例 `sub_question_validity_owner` |
| `_ASK_LIST_RE` / `_ASK_COUNT_RE` / `_GENDER_RE` / `_ORG_NOISE_RE` | 查清了：它们**已经只在降级路径生效**（规则初判 / 向量路由补槽 / 多任务子意图兜底 / 提示词素材）；模型路径的 `answer_shape`/`gender`/`role` 一律以模型为准（`intent_layer.repaired_slots` 只带 `subtasks`） | 不能直接删（删了降级路径上的「有几个人」会失答）。本轮把「已确认是兜底」写进 AGENTS.md §6，迁移动作留到「模型槽位在降级路径也可用」之后 |
| `content_semantics` 角色语义 | 词表已归一（P7），但「这是不是角色问句」仍由工程侧拍板 | 留在待清理（需模型 `slots.role` 支持） |
| `fast_path_guards` 4 条判据 | 逐条看了：`guard_group_owner` / `guard_unspoken` / `guard_whole_org` / `guard_redpacket` **已经只读模型槽位**；仍有问法语义的是 `guard_product_link` / `guard_top_leader` / `guard_pipeline_log` / `guard_pipeline_status` | 收敛到模型槽位需要先在意图提示词里给出可区分的槽位，而提示词体积守卫余量只有几十字符 → 属另一批（P3 续），本轮只把结论写进 AGENTS.md §6 |

**P8 追加（查清之后动手）：上面这条待清理里藏着两处真越权（I5），已修**

逐条审计 9 条 guard 的判据来源 + 活体测量（真实模型跑 18 条边界问题、量示例相似度分数）：

| guard | 判据来源 | 结论 |
|---|---|---|
| group_owner / unspoken / whole_org / redpacket | 只读模型槽位 | 已归模型 ✓ |
| build | 固定命令 | 规则层可靠识别，允许 ✓ |
| product_link / top_leader / pipeline_status | 问法形态 | guard 的本职（AGENTS.md：「这条快路径自己的准入条件（要哪些槽位、是不是固定命令、**问法形态对不对**）」） |
| pipeline_log | 模型槽位 + 问法形态 + 示例相似度 | 三层各司其职（见下） |

量到的关键事实（决定了**不能**简单迁模型，也决定了**不能**用词表枚举）：

- 模型**分不出**「构建日志 vs 构建状态」：两类问题的 `slots.action` 都是 `query`（偶尔 `view`/`log`）；
- 示例相似度**也分不出**：状态问法 0.69~0.86、日志问法 0.65~0.98，互相重叠
  （「这次构建成功了吗」0.86 > 「昨天那次构建怎么挂的」0.655）；
- 模型**没有**产品链接信号：`document_qa` 同时覆盖「把蓝湖链接发我」与「最近有哪些产品需求文档」；
- 但模型**能**分出「是不是构建问题」：构建域问题（日志/排障/状态/触发命令/Jenkins 链接）**11/11 全给 `build`**，
  定义型问题（「jenkins 是什么」「构建怎么配置」「怎么实现构建」「jenkins 是干什么的」）一律 `general`/`knowledge`，
  **从不**给 `build`；
- 示例相似度会把定义型问题算成日志：「jenkins 是什么」0.688、「构建怎么配置」0.662、「怎么实现构建」0.669，
  都 ≥ 兜底阈值 0.62 → 这就是越权的来源。

于是这批的正确处置不是「迁到模型」，也不是「换成词表」，而是**三层各司其职**，并修掉两处**真越权**（I5）：

1. `product_link` 原来只判话题词 → 「这个原型图是什么 / 怎么实现」「蓝湖是什么」会被抢答成产品链接清单
   （实测 `model_allows_fast_path` 全是 ALLOW，与门禁自己注释里的反例矛盾）→ 收紧为「话题词 + 明确索取词（或带 URL）」；
   话题词与索取词各只有一份（门禁 / 注册表 pattern / product_links 工具层共用）。
2. `pipeline_log` 原来「示例相似度一把梭」→ 定义型问题被抢答成构建日志。改成三层：
   - **是不是构建问题** → 模型拍板：`intent=build` / 排障意图 / `slots.action=log` 才算；
     `general`/`action`/`knowledge`（模型没认出来）一律不许用相似度抢答；
   - **日志 vs 状态** → 受控问法形态（`ENV_STATUS_RE` / `PIPELINE_STATUS_RE`），与状态侧同一套做法；
   - **构建域内的召回** → 示例相似度保留（`tests/test_real_intelligence.py` 明写：日志问法不许用词表枚举，那是假智能）。
   同时给 `build` 能力补登记日志/状态两条快路径——模型对构建类问题的真实意图就是 `build`，原先**不可达**。
3. 每条 guard 的判据来源登记进 `fast_path_guards.GUARD_JUDGMENT_SOURCE`，新增 guard 必须写明来源；
   黄金用例 `fast_path_guard_ownership` 校验登记完整 + 两处越权不复现 + 日志/状态分别命中 + `build` 能力对模型真实意图可达。

**教训（值得写进 AGENTS.md）**：清单上写着「→ 归 X 层」不等于那个层就是对的归属点——
`_GUARD_FILTER_WORDS` 就差点被搬到一个更晚的层，而那里根本来不及保护 multi_task 升级。
先问「谁消费这个判断、谁最早消费它」，再定归属。

### 验证

```powershell
python -X utf8 tests/run_verified.py --kinds unit      # 250 例全 PASS（新增 lexicon_single_source）
python -X utf8 -m pytest tests --ignore=tests/properties -q   # 1147 passed
python -X utf8 evals/run_answer_evals.py selftest      # ok=True
python -X utf8 evals/intent_badcase_eval.py            # failed=0
python -X utf8 evals/prompt_baseline.py --check        # 提示词基线一致（本轮未改提示词）
```

- `p1_replay_equivalence`（黄金录音回放差分零阻断）通过，说明本轮改动没有改变已录制回合的对外行为。
- 额外做了一次「重构前 vs 重构后」同夹具对照：6 个回合的发送文本、工具调用、未匹配项、异常**逐项相同**
  （behavior diffs = 0）。回放时仍报的 `request_drift` 是**既有问题**：录音是 12-16 录的，
  12-21 改过意图提示词，HEAD 上重放同样报，且行号一致 → 与本次改动无关。
- `tests/properties`（仓库自身的 pytest 命令按文档就是 `--ignore=tests/properties`）里有 2 条
  AST 守卫在 **HEAD 上就已经失败**（`test_no_bare_zip_call_proven_by_ast`、
  `test_no_unguarded_create_task_proven_by_ast`，都指向工作记录导出里的 `asyncio.create_task`），
  本次未引入、未修复，属存量问题。

### 仍然待办

| 阶段 | 内容 | 状态 |
|---|---|---|
| **P5 时间范围** | 「用户的时间说法 → 具体日期区间」收敛到单一归属点，契约声明 + 槽位补位 | **已落地**（2026-12-23）：`app/agent_core/time_range.py` + 契约 `slot` 绑定 + `fill_slot_params`；黄金用例 `calendar_time_range_owner` |
| **P5 续** | 意图阶段可见的工具清单只有名字，模型只能猜参数名 | 未做：应从 `TOOL_REGISTRY` 派生参数说明进意图 prompt（本次只把时间范围这条链路补齐） |
| **P6/P7 词表清理** | 遗留正则/词表归一到唯一出处（泛词、角色、高管、人名排除、字段断言行、时间措辞） | **已落地**（2026-12-23）：`app/agent_core/common/words.py` + `common/text.py::iter_claims` + `time_range.SLOT_TIME_WORDS`；黄金用例 `lexicon_single_source`；规则层拍板语义那批（猜题型/性别/范围词）仍待迁模型 |
| **P2 续 切换** | 影子数据积累到「能力与标签一致率」达标后，从提示词里删掉 32 个 tag 枚举、只留能力清单 | **已验收，暂不切**：能力通道 750 次调用 100% 有效、双写期与标签 375/375 一致；但去掉标签输出会让 5–8% 真实流量路由漂移（兜底桶上约 2% 实质退化），C5 答复质量未验证。详见 §7「P2 续切换验收」 |
| **P3 续** | 快路径的 guard 判定里还剩「模型语义」类判据（`is_log_question` 的示例相似度、`_is_log_question` 的 intent 优先） | 半做：已归位到门禁层，但仍属工程侧的语义近似 |
| **P4 续** | `reply_bot.py` 按阶段继续下沉 | 未做 |
| **P4 续** | 分阶段预算 + 故障策略集中（AGENTS.md 迁移表 P4） | 未做 |
| 验收 | `answer_eval` 的 `pass_rate` 与反问率需在真实流量上再取一轮样本（当前无新捕获样本） | 待补 |

> 工作区提示：本次开始时仓库里有一份**基于旧版本提交**的半成品补丁（引用了并不存在的
> `send_clarify_card`/`route_clarify_flow`、漏 import `detect_casual_mode`、把
> `_jenkins_no_false_queue_timeout` 写坏），已整份回滚后重新实现；回滚后基线 241 例全绿。

---

## §8 2026-12-24 续：200 字符核心 + 代码派生契约（影子验收，暂不切）

目标：把工具选择与参数交给 `TOOL_REGISTRY`、结构化字段交给 `OUTPUT_FIELDS`、
能力路由归一到 `CAPABILITIES`，32 tag / 195 示例退为观测与向量召回素材；
模型分不出的消歧继续留在 `fast_path_guards` / `chat_evidence_need`。

落地：`app/agent_core/compact_prompt.py`（`CORE_PROMPT` **99 字符** +
`build_tool_catalog` / `build_capability_index` / `build_output_schema` +
`validate_tool_decision` + `capability_from_tool_call`）、
`capabilities.resolve_route` 单条路由契约、`intent_admission` 能力口径归一、
`COMPACT_INTENT_PROMPT=0` 影子开关、验收 `--compact` 变体；
黄金 `tests/test_compact_capability.py`。

真实模型影子对照（`evals/capability_cutover_eval.py --kinds labeled --limit 40 --compact`，32 条标注样本）：

| 指标 | A 版（7676 字符双写） | C 版（99 字符核心 + 3358 字符派生契约） |
|---|---|---|
| 能力有效率 | 0.781（并发下模型超时拖低） | **1.000** |
| 两版路由一致率 | — | 0.531 |
| 标注准确率 | 0.781 | 0.719（**-6.25pp**） |

**结论：暂不切。** 99 字符核心 + 代码派生契约让能力有效率到 100%、总提示词缩 56%，
但「能力 → 工具集合」无法区分**共享同一工具集的细粒度能力**
（role_members / dept_members / executives 都是 `search_contact + list_group_members`；
leader / relationship / person_profile / contact_info 同理），因而 6 类典型混淆。
下一步方向：让模型直接输出 `tool + params`，由 `capability_from_tool_call` 从结构化
参数确定性派生能力（已落地纯函数与黄金用例），再跑同等影子验收；在此之前生产保持
`COMPACT_INTENT_PROMPT=0`，I1–I6 与现有双写能力通道不变。

