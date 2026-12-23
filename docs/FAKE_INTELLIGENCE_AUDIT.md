# 假智能审查清单（全仓）

> 目的：把「用词表/正则冒充语义理解」的写法逐项找出来，能改成真智能的改掉，
> 属于确定性边界/安全边界的说明为什么保留。新增判断必须先读本清单，禁止再扩大词表。

## 1. 判定标准

| 真智能 | 假智能 |
|---|---|
| 模型给出的结构化槽位（intent / slots / casual_mode / content_need / target_type）优先 | 用动词、名词、后缀枚举去猜用户想干什么 |
| 示例语义相似度（`app/agent_core/semantic_labels.py`）兜底，新增说法只补示例 | 关键词黑名单/白名单越加越长，换种说法就漏 |
| 判断收敛到一个唯一裁决点，下游只读结果 | 同一个判断在多个 handler 里各写一份 |
| 从工具结构化结果取事实，查不到就明说 | 从答案文本里猜「是不是没查到」再决定行为 |
| 领域闭集只用于**快路径门禁/安全拦截**，语义主判据仍是模型 | 领域闭集被当成唯一语义判据 |

## 2. 本轮已改正

| 位置 | 旧写法（假智能） | 新写法（真智能） | 回归用例 |
|---|---|---|---|
| `fast_path_guards.is_log_question`（原 `pipeline_service._is_log_question`） | `日志\|控制台\|失败原因\|为什么失败\|报错\|排它` 词表 + `构建\|流水线\|发布` 词表 | 模型 `build_troubleshoot/jenkins_log` / `build.slots.action=log` → 直接采信；模型没认出构建问题（`general`/`action`/`knowledge`）→ 不抢答；状态问法归 `pipeline_status`；其余用 `semantic_labels["build_log"]` | `test_real_intelligence.BuildLogSemanticsTest` |
| `app/agent_core/content_semantics._detect_command` | `构建\|打包\|发布\|jenkins\|流水线` 命中即 `build`（「发布会」也中） | 模型 `build` 类意图优先；否则 `semantic_labels["build_request"]` | `BuildCommandSemanticsTest` |
| `reply_bot._should_cache_answer` | 从答案文本枚举「查不到/隐私/超时/限流」决定是否缓存 | 只读结构化状态：`source` 是否可信、`abstain_kind`、`need_clarify`、`next_action` | `CacheDecisionTest` |
| `chat_analytics_tools.extract_correction_hint` | 用「X不是吗/先生/同学/老师/总/吧/呢」猜被纠正的人名 | 只读 `slots.target_ref` 等结构化字段；没有就返回空，不猜 | `CorrectionHintTest` |

## 3. 工作区内已完成的去词表化（本次一并交付）

| 位置 | 旧写法 | 新写法 |
|---|---|---|
| `tool_evidence.chat_evidence_need` | `_CONTENT_SUMMARY_RE` / `_CHAT_EVIDENCE_Q_RE` / `_CREATIVE_RE` / `_SOURCE_RE` / `COUNTING_QUERY_RE` 五组词表 | 模型 `slots.content_need`（count/transcript/summary/creative/none）优先；缺失时 `semantic_labels["chat_evidence"]` |
| `app/agent_core/casual_chat` | `PERSONA_RE` / `BANTER_RE` / `SOCIAL_GREETING_RE` 词表 | 模型 `slots.casual_mode` 优先；缺失时 `semantic_labels["casual"]`；群体画像认 `slots.target_type=group` 或语义 |
| `agent_intent._asks_about_self` | `_SELF_QUERY_RE` 枚举「你之前说过/预测过…」 | `semantic_labels["self_history"]` |
| `agent_intent.CREATIVE_RE` | `画\|绘制\|生成…图/海报/视频` 词表 | `semantic_labels["image_request"]` |
| `reply_bot._OTHER_BOT_MODEL_RE` | `app/agent_core/rules.py` 的语义启发式登记表 | `semantic_labels["other_bot_model"]`；`rules.py` 已删除 |
| `agent_intent` 岗位查询 | `_ROLE_TOKEN_BASE` 枚举 HRBP/CEO/总监/工程师… | `query_fragments` 残余名词片段 + 组织后缀；具体岗位由模型 `slots.role` 给出 |
| `app/agent_core/intent_layer` 部门范围 | `_DEPT_CUES` 枚举研发/财务/人力… | 组织名后缀 `部/部门/中心/组/科/室`，真实名称由组织树校验 |

## 4. 保留项及理由（不是假智能）

| 类别 | 代表 | 为什么保留 |
|---|---|---|
| 格式解析 | URL / messageId / mediaId / 时间日期 / 身份证 / 手机号 / MR 分支语法 | 这是语法解析，不是语义判断；用模型反而更不稳 |
| 安全边界 | `_UNSAFE_IMAGE_RE`、`_PROMPT_LEAK_RE`、`_SECRET_PATH_RE`、PII 脱敏 | 安全拦截必须确定性、可审计，不能交给模型「理解」 |
| 系统生成文本 | 澄清卡片提示语、撤回占位符、证据标记 | 匹配的是系统自己写死的文案，不是用户语义 |
| 领域闭集 | 请假类型（年假/病假…）、最高领导称谓（董事长/CEO…）、组织范围词（全公司/本群） | 闭集是业务事实/权限边界，只用于快路径门禁；语义主判据仍是模型意图 |

## 5. 仍待迁移（诚实列出，按风险排序）

| 位置 | 现状 | 风险 | 计划 |
|---|---|---|---|
| `leave_flow.is_leave_request / is_leave_query` | 用「帮我/我要/申请」+ 假期类型词表判定发起 vs 查询 | 高（写操作、审批） | 改为模型 `leave_query/action` + `slots.leave` 优先；词表只做写操作前的安全兜底，并补黄金用例 |
| `app/agent_core/fast_path._LINK_ASK_RE` | 不可信来源下用「链接/地址/发我」词表放行 | 低（仅快路径门禁） | 可换 `semantic_labels["link_request"]`；需评估 embedding 在门禁同步路径的延迟 |
| `agent_intent.SELF_LEADER_RE / OTHER_LEADER_RE / PROFILE_RE` | 汇报线/档案问法的规则先验 | 低（模型优先，规则只兜底） | 保留到意图模型覆盖这些问法后再删；删除前必须先补黄金用例 |

### 判为「保留」而不是「待迁移」

| 位置 | 为什么不是假智能 |
|---|---|
| `agent_intent._answer_covers_subquestion` | 它校验的是**答案形状**（列表项数量、顿号分隔、单人问句是否给出人名+职位），属于格式判定，不是猜测用户语义；语义层面的覆盖由 `sub_questions` + `covered_sub_ids` 决定，这里只是宁松勿严的最后兜底 |
| `leave_flow._LEAVE_CUE_RE` 中的假期类型闭集 | 假期类型是**业务闭集**（年假/病假/产假…），新增类型本来就要走配置与审批模板；判定「发起 vs 查询」的部分仍按上表迁移 |
| `reply_bot.TOP_LEADER_Q_RE` | 最高领导称谓是**组织事实闭集**，且只在模型已给 `leader` 意图时用于选检索词，不单独决定意图 |
| `app.agent_core.preprocess._PERMISSION_DENIED_MARKERS` | 匹配的是本系统工具网关自己写死的拒绝文案，属于内部契约，不是用户语义 |

## 6. 防回流

- `tests/test_real_intelligence.py::NoLegacyWordListTest` 断言旧词表符号已删除；
- `evals/check_labels.py` 校验标签集与示例；
- 新增语义判断时，只能：①读模型结构化槽位；②补 `semantic_labels` 示例；
  ③在唯一裁决点实现。**禁止**再往 handler 里加关键词 if。
