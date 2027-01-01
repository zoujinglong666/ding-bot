# 文档地图与整理（docs/README.md）

> 本文件是整个仓库的「文档索引 + 口径说明」：每份文档回答什么问题、是否仍是现行口径、什么时候该读它。
> 盘点截至提交 `f434747`（2026-12-27）。新增/移动文档时请同步更新本页。

---

## 1. 权威层级（口径冲突时按此裁决）

1. **`AGENTS.md` 的不变量（I1–I6）与禁止事项** —— 强制规则，最高优先级。
2. **`docs/PITFALLS.md`** —— 真实事故实录，每个不变量背后的历史依据。
3. **`PROJECT_GUIDE.md`** —— 功能、架构、提示词工程、质量体系与运维速查的唯一全貌文档。
4. **专题设计文档**（`PIPELINE.md` / `REPLAY.md` / `ARCHITECTURE_REVIEW.md` / `FAKE_INTELLIGENCE_AUDIT.md` / `INTENT_CONTRACT_PLAN.md` / `AGENT_REACH.md` / `MCP.md`）
5. **历史规划/迭代记录**（`ROADMAP_NEXT_GEN.md`、`docs/superpowers/`）—— 代表当时的设计与决策，若与现状不一致以 `AGENTS.md` §6 实施记录和代码为准。

> 注意：`PROJECT_GUIDE.md` 自称「唯一权威文档」，但**与 `AGENTS.md` 冲突时以 `AGENTS.md` 的不变量与禁止事项优先**（`AGENTS.md` 开头已声明）。

---

## 2. 根目录文档

| 路径 | 定位 | 什么时候读 | 维护约定 |
|---|---|---|---|
| `AGENTS.md` | 写给 AI Agent 与人类评审者的强制规则：不变量 I1–I6、禁止打补丁、代码地图、债务与迁移清单、验证命令、评审清单 | **任何改动前必读** | 新增/收敛债务时更新 §6「待清理/已收敛」；新增归属层更新 §5 代码地图 |
| `PROJECT_GUIDE.md` | 项目完整指南：一句话认识、能力清单、权限边界、消息的一生、提示词工程、质量体系、代码地图、运维速查、对外讲法 | 新人入门、写文档/对外介绍 | 功能与架构全貌变化时更新；具体符号位置以 `AGENTS.md` §5 为准 |

---

## 3. `docs/` 专题文档

### 3.1 架构与流水线

| 文档 | 回答什么 | 现状/口径 | 主要出处 |
|---|---|---|---|
| `docs/PIPELINE.md` | 六阶段裁决（准入/意图/计划/覆盖/发送/降级）各回答什么问题、纯裁决在哪个文件、主链长什么样 | 现行 | `reply_bot._stage_*` + `app/agent_core/pipeline/` |
| `docs/ARCHITECTURE_REVIEW.md` | 为什么「感觉不够智能、规则太多」的架构诊断；语义归模型/可靠性归确定性的分层重构；P1–P4 实施记录、能力直出切换验收、紧凑 prompt 评述 | 诊断全文仍有效；**§1 量化数据是 2026-12-22 快照**，后续进展看 §7/§8 与 `AGENTS.md` §6 | `app/agent_core/capabilities.py`、`intent_contract.py`、`evals/capability_cutover_eval.py` |
| `docs/FAKE_INTELLIGENCE_AUDIT.md` | 全仓「用词表/正则冒充语义理解」的判定标准、已整改项、合理保留项、仍待迁移项与防回流规则 | 现行审查清单；新增判断前先读 | `common/words.py`、`semantic_labels.py`、`time_range.py` |
| `docs/INTENT_CONTRACT_PLAN.md` | 意图层契约治理方案（PR1–PR6）：观测补齐、门禁覆盖、输出契约扩展、下游迁移、策略路由收口、规则瘦身 | **治理方案**；已落地部分以 `AGENTS.md` §6 和代码为准 | `app/agent_core/intent_contract.py`、`intent_admission.py` |

### 3.2 事故与质量

| 文档 | 回答什么 | 现状/口径 | 主要出处 |
|---|---|---|---|
| `docs/PITFALLS.md` | **45 个真实事故**：现象 → 用户原话/日志 → 逐层根因 → 否决的备选方案 → 修法（唯一归属）→ 黄金用例 → 边界 → 教训 | 现行；**坑编号不按时间排序**（如 17 排在 11 之后），引用时按编号 | 每坑末尾的黄金用例名、`tests/run_verified.py` |
| `docs/REPLAY.md` | 回合回放器：record / replay / diff / audit 的定位、用法与边界；为什么重构等价性可以被证明 | 现行 | `app/agent_core/replay/`、`tests/fixtures/replay/` |
| `docs/INTERVIEW_QUESTIONS.md` | 本次新增：AI 面试官视角的简历深挖题库（**AI 应用工程向，40 题** + 60 秒回答模板 + 压力追问及逐题解答思路 + 参考要点 + 真实事故/黄金用例出处 + 评分建议） | 本次整理产出 | 全部条目均可回溯到上述文档与代码 |
| `tests/verified_report.md` | 回归验证报告（运行 `tests/run_verified.py` 生成） | **产物，非手写文档**，以最后一次运行为准 | `tests/run_verified.py` |

### 3.3 接入与规划

| 文档 | 回答什么 | 现状/口径 | 主要出处 |
|---|---|---|---|
| `docs/AGENT_REACH.md` | 外部平台只读工具 `agent_reach`：渠道表只信 `agent-reach channels`、只读白名单、失败前缀不入证据、安装/登录/排障 | 现行 | `app/tools/agent_reach_tools.py`（以实际代码位置为准） |
| `docs/MCP.md` | 外部 MCP 服务接入：单一只读工具 `mcp`（`server + tool + args`）、失败不缓存不当证据、设计约束 | 现行 | `app/tools/mcp_tools.py`、`ToolRegistry["mcp"]` |
| `docs/QUICK_START.md` | 小白部署指南：DWS CLI 登录、`.env` 配置、启动与禅道接入，全程不改代码 | 现行（部署步骤） | `start.bat`、`.env` 样例 |
| `docs/ROADMAP_NEXT_GEN.md` | 2026-12-15 的下一代迭代方向规划（定位锚点：组织内单点可信赖的智能协作入口） | **历史规划**，不是现状清单 | 现状读 `AGENTS.md` §6 与 `PROJECT_GUIDE.md` |

---

## 4. 迭代设计与计划（`docs/superpowers/`）

| 文件 | 定位 |
|---|---|
| `docs/superpowers/specs/2026-12-26-log-panel-v2-design.md` | 执行日志面板 v2 设计：只读约束、单文件前端、后端只读接口扩展、Tab 信息架构、URL 状态 |
| `docs/superpowers/plans/2026-12-26-log-panel-v2.md` | 对应实现计划与任务拆解 |

> 约定：`docs/superpowers/specs/` 放已确认的设计，`docs/superpowers/plans/` 放实现计划；落地后同步到 `AGENTS.md` §6 与对应专题文档。

---

## 5. 代码即文档（不在 Markdown 里、但必须知道的「活文档」）

| 类型 | 位置 | 为什么算文档 |
|---|---|---|
| 能力注册表 | `app/agent_core/capabilities.py::CAPABILITIES` | 一个能力只登记一处；`INTENT_ROUTES` / `INTENT_TOOLS` / `FAST_PATHS.intents` / `INTENT_DEFINITIONS` / `ANSWER_COMPLETE_INTENTS` 全是派生视图，启动期 `validate_registries` 校验一致 |
| 快路径门禁 | `app/agent_core/fast_path.py` + `fast_path_guards.py` | `FastPathSpec` 声明意图白名单/来源策略/guard；`GUARD_JUDGMENT_SOURCE` 登记每条 guard 的判据来源 |
| 黄金用例 | `tests/run_verified.py`（注册名如 `p1_clarify_authority_model`、`smart_session_end`、`task_eval_fixture_gate`） | 每个不变量/事故都有对应的可执行验收条目 |
| 任务级评测集 | `evals/task_cases.json`（50 条：14 条真实事故/回归来源 + 36 条显式 `synthetic:<category>` 合成标注） | 任务级门禁数据集，带来源可解析校验与 PII 校验（`evals/task_dataset.py`） |
| 答案级评测集 | `evals/answer_cases.json`、`evals/baseline_report.json` | 答案级 KPI：`forbidden_rate` / `fact_hit_rate` / `coverage_rate` / `abstain_accuracy` / `pass_rate`（口径见 `AGENTS.md` §10） |
| 任务级基线报告 | `evals/task_baseline_report.json` | 合成参考夹具的门禁报表（**合成参考，非生产采集**） |
| 单出口/架构守卫 | `tests/test_single_send_exit.py`、`tests/test_ownership_guards.py`、`tests/test_pipeline_phases.py` | 把「主链 ≤5 个 if」「发送只出一个口」等架构约束变成可执行测试 |
| 状态路径守卫 | `tests/test_runtime_state.py::TestStateDirIsolation` | 保证测试进程不写生产 SQLite / histories |
| 日志面板 v2 回归 | `tests/test_log_panel_v2.py`、`tests/test_diagram_and_trace_panel.py` | 只读接口、筛选/分页/汇总/对比/运行中 trace、前端零外部资源标记 |

---

## 6. 推荐阅读路径

| 目的 | 阅读顺序 |
|---|---|
| 第一次接触仓库 | `PROJECT_GUIDE.md` → `AGENTS.md` §0–§5 → `docs/PIPELINE.md` → `docs/REPLAY.md` |
| 改意图/路由/快路径/澄清 | `AGENTS.md` §1–§5 → `docs/ARCHITECTURE_REVIEW.md` → `docs/FAKE_INTELLIGENCE_AUDIT.md` → `docs/PITFALLS.md` 坑 1/3/15/17/29/39–42 → `tests/test_intent_contract.py`、`test_intent_quality.py` |
| 改发送/覆盖/多任务 | `AGENTS.md` I1/I2 → `docs/PIPELINE.md` → `docs/PITFALLS.md` 坑 2/5/11/25 → `tests/test_pipeline_phases.py`、`tests/test_single_send_exit.py`、`tests/test_group_delivery_dedup.py` |
| 查事故/做回归/做回放 | `docs/PITFALLS.md` → `docs/REPLAY.md` → `tests/run_verified.py` 对应用例名 → `evals/answer_cases.json` |
| 接新工具/外部平台 | `docs/AGENT_REACH.md` / `docs/MCP.md` → `AGENTS.md` §5（工具参数装配/失败归因/Schemas） → `app/agent_core/tools/registry.py`、`app/tools/tool_evidence.py` |
| 评测与可观测 | `AGENTS.md` §10 → `evals/task_eval.py`、`evals/task_dataset.py` → `evals/answer_dashboard.py` → `docs/superpowers/specs/2026-12-26-log-panel-v2-design.md` |
| 面试/对外讲项目 | `PROJECT_GUIDE.md` §8「怎么把它讲给别人听」→ `docs/INTERVIEW_QUESTIONS.md` → 引用到的 `PITFALLS.md` 坑号与黄金用例 |

---

## 7. 整理时确认的「口径注意点」（避免误读）

1. **`ARCHITECTURE_REVIEW.md` 不是现状报告**：§1 的量化（如 `reply_bot.py` 10039 行 / ~521KB）是 2026-12-22 快照；能力直出切换验收结论是「**暂不切**」——保留双写与 32 个 tag 枚举，不要当成已删。
2. **`INTENT_CONTRACT_PLAN.md` 是方案不是完成清单**：PR1–PR6 的落地情况以 `AGENTS.md` §6 实施记录与代码为准。
3. **`ROADMAP_NEXT_GEN.md` 是 2026-12-15 的方向规划**：其中的架构图/代码行数/用例数已过时，不要引用为现状。
4. **`PITFALLS.md` 的坑编号不是时间顺序**（坑 17 排在 12 之前、坑 20–31 与 32–45 跨日期）；跨文档引用一律用「坑 N + 标题」。
5. **测试基线是动态的**：截至 `f434747`，pytest 全量 1299 passed + 28 failed（28 个为 clean HEAD 同款既有失败）；`run_verified.py --kinds unit` 的既有 FAIL/NOT_RUN 与 clean HEAD 一致。任何汇报都需区分「既有失败」与「本次回归」。
6. **数据来源分层**：`evals/task_baseline_report.json` 与 `evals/fixtures/task_records_synthetic.jsonl` 为**合成参考夹具**；`evals/baseline_report.json` 是答案评测基线；对外/简历引用时必须注明口径，不得把合成夹具指标当生产指标。
7. **P0/P1 口径**：P0 = 50 条标注任务集 + `evals/task_eval.py` 任务级评分 + `task-score` 门禁；P1 = `TaskSpec` 统一契约 + `plan.from_intent` 局部隔离/重复拒绝 + `_run_plan` 多步修复与 artifacts 归属 + 意图工具参数元数据派生。两者均已落地并有黄金用例。
8. **日志面板只读**：`evals/answer_dashboard.py` 全部查询 `mode=ro`，不写库、不发消息、不执行写工具；「自修复中心」展示的是自我修复台账，不是可在这里触发的动作。
