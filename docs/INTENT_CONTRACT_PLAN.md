# 意图层契约治理方案

> **一句话**：把意图阶段的「模型输出 + 规则重算 + 各处门禁」收敛成一份可校验的
> `IntentContract`，让范围、目标、约束、风险、子问题来源只由意图层裁决一次，
> 下游只消费契约，不再各自从原文用正则二次猜。
>
> 对应 `AGENTS.md` 的 I2（覆盖必达）、I4（事实必有据）、I5（快路径不越权）、
> I6（写操作必确认）；原则是「同一判断只有一个归属点，先失败用例再改代码」。

---

## 0. 现状核查（2026-12-18）

以下为对意图层 5 个根因假设的代码事实核查，方案按这些事实排期：

| # | 根因 | 现状 | 关键位置 |
|---|---|---|---|
| 1 | 意图输出带宽不足 | **成立**：prompt JSON schema 只有 15 个顶层字段，无 `targets/focus/constraints/superseded/risk_flags`；targets 藏在 `slots.target*`，约束由 `constraints._CONSTRAINT_RE` 正则重抽，风险由 `content_semantics._detect_risks` 正则重算，`superseded` 只存在于记忆库 | `app/intent/agent_intent.py:567-690`、`app/agent_core/constraints.py:13-15`、`app/agent_core/content_semantics.py:148-152,189` |
| 2 | 契约覆盖与门禁实权 | **部分**：`decide_gate` 已对所有意图强制运行（`INTENT_GATE_ENFORCE_ALL` 默认 `1`），但 `INTENT_DEFINITIONS` 只有 6 个意图（`ALLOWED_INTENTS` 32 个、prompt 列 30 个）；空定义走 `allowed_modes=MODES`、`risk=low` 默认放行；`gate == "confirm"` 在 `_stage_intent` 无消费分支；`parse_intent_contract` 仍用 `_question_explicit_scope(question)` 从原文取 scope | `app/agent_core/intent_contract.py:33-94,189-215,247-273`、`app/runtime/reply_bot.py:626,8286-8326` |
| 3 | 策略低阈值覆盖契约 | **成立**：`RoleplayComparePolicy.match` 只拦可信来源且意图不属 `{chitchat, general}` 的情况；`SemanticPattern("roleplay", ("yes",), min_score=0.55)` 可在 `chitchat/general` 内改走 roleplay 并跳过 `person_fact_gate`；不可信来源反而 fail-open；关闭开关时的 legacy 分支绕过统一策略入口 | `app/agent_core/policies.py:23-26,44-72`、`app/runtime/reply_bot.py:7322,7727,8424` |
| 4 | 观测缺意图语义字段 | **部分**：统一观测补了 `model.called`（latency/tokens/purpose 等）、`stage.completed`、`turn.completed.stages`；但 `sub_questions_source` 只消费不落观测，`intent.decided` 仅含 `raw_intent/intent/scope/route/tools/conflicts/confidence/rationale`，缺 gate/mode/shape/sub_questions/契约字段，`answer_shape` 不进 trace | `app/agent_core/intent_layer.py:162-172,391-398`、`app/runtime/reply_bot.py:8259,8287-8291` |
| 5 | 规则/别名/归一层膨胀 | **成立**：prompt 6900 字、`<rules>` 22 条（含 15b/15b2/15c）、`INTENT_ALIASES` 30 条、`ROUTE_ALIASES` 3 条、`_coerce_intent_name` 31 行、`_normalize_intent_result` 142 行、9 条 examples | `app/intent/agent_intent.py:567-690,928,1011,1058`、`app/agent_core/intent_contract.py:97-101` |

---

## 1. 目标归属（每类判断只留一处）

| 判断 | 唯一归属点 | 要清理的副本 |
|---|---|---|
| 意图输出 schema / 枚举 / 必填校验 | `app/agent_core/intent_contract.py` | `parse_intent_contract` 里的原文 scope 正则、`infer_missing_slots` 的 `_SLOT_HINTS` |
| 语义裁决（范围 / 冲突 / 子问题升级） | `app/agent_core/intent_layer.py` | `content_semantics.analyze_content` 里重复的 `resolve_intent_decision` 重算 |
| 模型调用与兜底构造 | `app/intent/agent_intent.py` | `_normalize_intent_result` 与契约层重复校验、互相 import |
| 策略 / 快路径准入 | `app/agent_core/fast_path.py`（策略并入同一套门禁语义） | `policies.py` 自带的 `_model_disagrees`、`V2_POLICY_ROUTER_ENABLED=0` legacy 分支 |
| 用户约束 | 契约 `constraints` → `constraints.py` 只负责跨轮存取 | `ConstraintStore.extract` 的 `_CONSTRAINT_RE` |
| 风险标记 | 契约 `risk_flags` + 受控枚举表 `RISK_FLAGS` | `content_semantics._detect_risks` 正则 |
| 观测 | `_stage_intent` 发 `intent.contract`；`model_gateway` 发 `model.called` | 各处手写 `model.called` / 零散 trace key |

---

## 2. 分阶段方案（PR1 → PR6）

每个阶段都遵守：**先写失败用例（`tests/run_verified.py` 或对应 `tests/test_*.py`）→ 改代码 →
全量验证 → 回填 `evals/answer_cases.json`**。不允许新增关键词/正则补丁，不允许改模型，
`LLM_MODELS` / `INTENT_MODELS` 保持现状。

### PR1：观测补齐（无行为变化）

**先写失败用例**（`tests/test_observability.py`）
- 意图阶段结束后 `journal_events` 存在 `intent.contract`，且含
  `intent/raw_intent/mode/gate/contract_version/scope/answer_shape/confidence/
  sub_questions_count/sub_questions_source/missing_slots/plan_tools/risk_flags`。
- `request_traces` 可查 `sub_questions_source`、`answer_shape`、`intent_source`、`risk_flags`。
- 不得重复发 `model.called`（网关是唯一发点）。

**改动**
- `app/runtime/reply_bot.py:8286-8291` 在 `apply_intent_contract` + `decide_gate` 之后发一次
  `journal_emit("intent.contract", ...)`；文本字段截断 ≤120 字，不落敏感内容。
- `_trace_set` 补 `sub_questions_source`、`answer_shape`、`intent_source`、`risk_flags`；
  `turn.completed` 补 `gate`。
- 不在 handler / 分支里各自补打点。

**验收**：观测单测 + 全量 unit 绿；现有 `evals/softcase_live_eval.py` 输出中可见 `gate` 与
`sub_questions_source`。

### PR2：契约全覆盖 + 门禁真正接管

**先写失败用例**
- `intent_contract_coverage`：`set(INTENT_DEFINITIONS) == set(ALLOWED_INTENTS) == prompt 意图集合`，
  每个定义含 `description/positive_examples/negative_examples/required_slots/allowed_modes/risk`。
- `gate_unknown_intent_fails_closed`：未注册意图返回 `clarify`，不得 `continue`。
- `gate_mode_matrix`：逐意图 × 逐 mode；`missingSlots` → `clarify`；`reject` → `reject`；
  `confidence < 0.35` → `clarify`。
- `gate_no_confirm_state`：`decide_gate` 不再返回 `confirm`；写操作确认只由
  `TOOL_REGISTRY.requires_confirmation` + `pending_action` 承担（I6 唯一状态机），
  现有请假确认挂起黄金用例保持绿。
- `slot_requirements_from_registry`：缺失槽位只按 `INTENT_DEFINITIONS[intent]["required_slots"]`
  判定，不再被 `_SLOT_HINTS` 正则“猜已有”。

**改动**
- 补齐 32 个意图定义；`description/positive_examples/negative_examples` 与
  `app/agent_core/intent_exemplars.py` 对齐并成为 prompt `<intents>` 段的唯一数据源。
- 审计 `group_owner` / `top_leader`：不会由模型或向量层产出就移出 `ALLOWED_INTENTS`，
  会产出就补进 prompt + 定义表，消除「32 个允许 / 30 个有描述」的漂移。
- `intent_contract.py`：
  - `decide_gate`：删除空定义默认放行；未知意图 fail-closed 返回 `clarify`；返回集合收敛为
    `continue/clarify/reject`，删除 `confirm` 分支及对应文案。
  - `parse_intent_contract` 只做纯校验/归一；`_question_explicit_scope(question)` 的下沉到
    `intent_layer.resolve_intent_decision`（范围裁决本就归它）；`_normalize_plan` /
    `_normalize_sub_questions` 归属契约层，解除 `intent_contract → agent_intent` 反向依赖。
  - 删除 `_SLOT_HINTS`；不可信来源不做正则救援（对齐 I5）。
  - `infer_missing_slots` 只读定义表 + 唯一槽位别名表。
- `reply_bot._stage_intent`：删除 `GATED_INTENTS` / `priority` 影子分支，所有已注册意图统一过门禁；
  `INTENT_GATE_ENFORCE_ALL` 仅保留一个发布周期作应急开关。

**验收**：`tests/test_intent_contract.py` + `tests/run_verified.py --kinds unit` 全绿；
`evals/answer_cases.json` 回填「查请假 vs 发起请假」「吐槽 vs 查档案」；
通过 `intent.contract` 观察 clarify 率，误澄清改定义、不放宽门禁。

### PR3：扩展输出契约（targets / focus / constraints / risk_flags / superseded）

**先写失败用例**
- 契约解析矩阵：非法枚举丢弃、目标 `name` 必须可溯源（防编造，对齐 I4）、
  缺字段给默认值且观测标 `present=false`，不回退正则。
- 带约束句（「只要结论不要过程，用中文」）→ `constraints` 非空并注入后续生成。
- 「不是昨天那个，是前天的」→ `superseded` 非空，答案按最新要求。
- `implementation_probe` 由契约 `risk_flags` 触发，删除旧 `_detect_risks` 后行为等价。
- 既有黄金 `single_request_constraint_clauses`（「画X，并且要求真实4K高清」不拆多任务）保持绿。

**改动**
- `IntentContract` 扩展，版本号升至 `2026-12-18.1`：
  - `targets: tuple[{kind, ref, name}]`，`kind ∈ {person, role, dept, group, org, doc, channel, other}`；
    与 `slots.target/target_ref/target_name/target_type` 在 `apply_intent_contract` 一处双向投影，
    handler 继续读 `slots` 不改。
  - `focus: str`（≤80 字，核心诉求；缺失用 `goal`）。
  - `constraints: tuple[str, ...]`（用户显式限制，原话截断 ≤160 字）。
  - `risk_flags: tuple[str, ...]`（受控枚举表 `RISK_FLAGS`，每项声明下游处置，未知值丢弃并计数）。
  - `superseded: tuple[{field, previous, current}]`（本轮/跨轮被推翻的要求）。
  - `sub_questions_source ∈ {model, fallback, none}` 进入契约本体。
- `INTENT_SYSTEM_PROMPT`（`app/intent/agent_intent.py:567`）：`<output>` schema 加上述字段，
  补 3 条示例（约束、纠正、目标）；`<intents>` 段改由 `INTENT_DEFINITIONS` 生成，抵消字数增长。
  改完显式执行 `python -X utf8 evals/prompt_baseline.py --update`，并在 PR 说明差异。
- 先影子接：新字段随 `intent.contract` 落观测，下游暂不消费；一个发布周期内对比模型约束召回
  与旧正则，达标后再切消费方。

**验收**：契约单测 + 全量 unit；prompt baseline 有意更新；`softcase_live_eval` 人工对比；
`model.called(purpose=intent)` 的 tokens / latency_ms 不显著恶化。

### PR4：下游消费迁移、删除重复抽取

**改动**
- `content_semantics.analyze_content` 直接投影契约的 `intent/scope/targets/answer_shape/risk_flags`，
  删除 `_detect_target` / `_detect_risks`；`_detect_command` 只保留固定命令（proxy/mr/clock），
  这类不是意图语义。
- `constraints.py`：删 `_CONSTRAINT_RE` 与 `ConstraintStore.extract`，`add` 改为接收契约
  `constraints`。跨轮仍用现有 TTL 存储；内存 dict 在多 worker/重启丢失的问题另列债务，不扩面。
- `reply_bot.py:8532-8544`：`intent_hint` 改由 `intent_contract.render_intent_hint(contract)` 一处生成
  （goal/focus/targets/constraints/risk_flags/superseded），删本地拼接。
- `reply_bot 8071` 的 `implementation_probe` 改为读契约 `risk_flags`。
- `superseded` 至少接两处：`render_intent_hint` 告知规划/生成旧要求作废；coverage 补答不再把被推翻
  的子问题当缺口。

**验收**：用 `app/agent_core/replay` 对关键回合录基线做 `diff`，零阻断；黄金用例覆盖约束 / 风险 /
纠正 / 多目标；全量 unit + pytest 绿。

### PR5：策略路由收口（RoleplayComparePolicy）

**先写失败用例**
- `policy_untrusted_denied`：来源为 `rule-fallback / rate-limit`（或无来源）时任何策略不得命中
  （当前 `_model_disagrees` 对非可信来源返回 False，存在 fail-open）。
- `roleplay_requires_contract`：模型判 `chitchat/general` 之外的意图时，不得被 0.55 语义阈值改写成
  roleplay；只有契约明确时（`intent=chitchat` + `casual_mode=roleplay` 或新增 `roleplay` 意图）才走。
- `normal_chitchat_not_hijacked`：普通吐槽/寒暄不得误入角色扮演话术。

**改动**
- `Policy` 增加声明 `allowed_intents: frozenset[str]`、`untrusted="deny"`、可选 `guard`；
  `PolicyRouter.handle` 统一调用与 `fast_path.model_allows_fast_path` 同构的单一门禁
  （可抽 `policy_gate` 复用），删除 `_model_disagrees`。`OtherBotModelPolicy` /
  `BatchAvatarPolicy` / `V2BuildPolicy` / `ChatRankPolicy` 一并迁入声明。
- 角色扮演归属（二选一，实现前用 golden 定）：
  - 首选：`casual_chat` 的 `CASUAL_MODES` 增加 `roleplay`，prompt 规则 + 示例同步；
    `RoleplayComparePolicy.match` 只认可信契约 `intent=chitchat & casual_mode=roleplay`；
    删除 `_ROLEPLAY_COMPARE_RE` 作为意图匹配条件（`reply_bot.py:7322` 的 0.55 阈值退场）。
  - 备选：注册专用意图 `roleplay`（`INTENT_DEFINITIONS` + exemplars + prompt + `ROUTE_ALIASES`），
    同样只认可信契约。
- 删除 `V2_POLICY_ROUTER_ENABLED=0` 的 legacy 分支（`reply_bot.py:7727`），应急靠 PR 回滚。

**验收**：策略门禁矩阵测试（对齐 `_fast_path_matrix` 风格）+ 全量 unit；软技能 live eval 中
「角色扮演 / 吐槽」类不再误触发。

### PR6：归一 / 别名 / 规则瘦身（结构债）

- 拆 `agent_intent._normalize_intent_result`（142 行）：字段枚举 / 截断 / 归一合并进
  `intent_contract`；`agent_intent` 只留模型调用 + fallback 构造。
- `INTENT_ALIASES`（30 条）+ `ROUTE_ALIASES`（3 条）+ `_coerce_intent_name`（31 行）收敛为一张
  声明式映射表；默认删除模糊相似度兜底，非法意图 → 弃权/澄清（fail-closed），保留的别名必须有
  golden 引用。
- Prompt 压缩：`<intents>` 由定义表生成；`<rules>` 中能从 `INTENT_DEFINITIONS`/枚举固化的内容移出；
  目标 ≤5000 字、规则 ≤14 条、去掉 `15b/15b2/15c` 子编号。每次压缩跑 prompt baseline 更新 +
  live eval 对比，指标不降才合入。
- `tests/test_ownership_guards.py` 增加守卫：意图定义只在 `intent_contract`、示例只在
  `intent_exemplars`、别名只有一张表、约束抽取只在契约一处、`intent_contract.py` 内不得出现
  对用户原文的正则扫描。

---

## 3. 总体验收

每个 PR 固定执行：
```powershell
python -X utf8 tests/run_verified.py --kinds unit
python -X utf8 -m pytest tests --ignore=tests/properties -q
python -X utf8 evals/prompt_baseline.py --check
```

- 改 prompt 时先 `--update` 再 `--check`，并在 PR 说明差异。
- 每起真实 badcase 回填 `evals/answer_cases.json`（答案级口径，不用意图标签 KPI 代替）。
- 涉及行为变化（PR2/PR4/PR5）先用 `app/agent_core/replay` 录基线并做 `diff` 零阻断。
- `evals/softcase_live_eval.py` 只作真实模型人工诊断，不进 CI；运行前确认 `AGENT_STATE_DIR`
  指向临时目录，不写生产状态库。

---

## 4. 风险与回滚

| 风险 | 对策 |
|---|---|
| 提示词变长导致意图准确率 / 延迟波动 | 用 `model.called` 对比 tokens / latency_ms；`<intents>` 生成化抵消增量；live eval 对比后才保留 |
| 门禁全覆盖后澄清率上升 | 看 `intent.contract` 的 gate 分布，改 `required_slots` 定义，不放宽门禁 |
| 模型漏填新字段 | 观测 `present=false`，不自动回退正则；影子期对比旧正则召回达标后再切消费方 |
| 写操作确认出现第二状态机 | `decide_gate` 只返回三元；确认唯一归属 `TOOL_REGISTRY.requires_confirmation` + `pending_action`（I6） |
| 需要回滚 | PR2 保留 `INTENT_GATE_ENFORCE_ALL` 一个发布周期；其余按 PR 独立回退，不跨 PR 耦合 |

---

## 5. 非目标（本方案不做）

- 不更换模型（`LLM_MODELS` / `INTENT_MODELS` 不动）。
- 不把约束存储的进程内 dict 迁到 `StateDict`（多 worker / 重启持久化单列债务）。
- 不做 AGENTS.md 里 P4 的分阶段预算与超时截断。
- 不重写 `reply_bot.py`；判断只下沉到上述唯一归属点。
