# ding-bot

钉钉群 AI 助手。支持群聊问答、文档/群消息检索、GitLab 代码问答、提交审查与自动构建、图片/多图生成、多任务 Plan-and-Solve 等能力。

## 设计文档

统一设计与开发文档见 `AGENT_DESIGN.md`，原 `V2_DESIGN.md` 与 `LANGCHAIN_MIGRATION.md` 已并入，不再单独维护。

智能意图层专项设计见 `INTENT_LAYER_DESIGN.md`：说明如何从「意图即路由」升级为「意图决策」，解决范围错判导致的答非所问。

Agent 平台架构调研与 P0 优先级见 `AGENT_ARCHITECTURE_RESEARCH.md`：汇总 GitHub 主流方案的借鉴点，并映射到本项目模块与实施顺序。

## 环境要求

- Python 3.11+
- Windows / Linux 均可（默认按当前部署环境配置）

## 启动

```bash
pip install -r requirements.txt
cp .env.example .env   # 填写真实配置
python -X utf8 -u reply_bot.py
```

运行后可通过 `health.json` 查看心跳；日志统一写入 SQLite 数据库 `agent_logs.sqlite`，不再生成文本文件日志。

事件流偶发漏投时，机器人每 30 秒回看最近 120 秒的群历史，自动补投被漏掉的 `@机器人` 消息；事件流与补偿共用 `messageId` 去重，不会重复回复。可通过 `MISSED_MSG_CATCHUP_SECONDS` / `MISSED_MSG_LOOKBACK_SECONDS` 调整。

## 测试流程（证据化）

`tests/run_verified.py` 是主入口：每个用例显式声明**预期值**，运行后记录**实际值**，逐条对比并输出 Markdown 报告。

```bash
python -X utf8 tests/run_verified.py --report tests/verified_report.md
python -X utf8 tests/run_verified.py --kinds unit --quiet
```

规则：

- 存在 FAIL / ERROR 时退出码为 1，不允许「跑不起来也算过」。
- 有副作用的用例（真实创建 MR、真实发群消息、真实触发构建、卡片回调）显式登记为 `NOT_RUN`，**不计入通过**，报告里单列「未验证项」。
- 用例分三类：`unit`（模拟外部 IO）、`integration-readonly`（真实只读调用 DWS/GitLab/意图模型）、`integration-write`（默认不执行）。
- 失败项必须带场景、预期、实际、错误、复现步骤和 traceback。

原有 `python -m unittest discover -s tests` 仍然保留，用于快速回归。

### 质量门禁（CI）

`.github/workflows/ci.yml` 把以下检查设为合并门禁，任一项失败即退出 1：

```bash
python -X utf8 evals/task_dataset.py --check          # 50 条任务集结构与 dev/holdout 切分
python -X utf8 evals/prompt_baseline.py --check       # 提示词 hash 漂移
python -X utf8 tests/run_verified.py --quiet          # 证据化测试（FAIL/ERROR 阻断）
python -X utf8 evals/run_evals.py --layer vector --min-precision 0.9  # 黄金集 + 改写集
```

`evals/task_cases.json` 当前是 50 条脱敏结构模板（`metadata.real=false`），**不能用于灰度验收结论**；替换为生产脱敏日志后把 `real` 置为 `true`。提示词有意修改后需执行 `python -X utf8 evals/prompt_baseline.py --update` 更新基线。`tests/test_proactive_self_filter.py` 防止机器人自身回复被主动链路当成委派任务，造成同一问题回复两次；`tests/test_message_sanitizer.py` 防止 `<tool_call>` / `[TOOL]` 内部标记泄漏到群里引发机器人互聊。多机器人共存时必须把其他机器人名字写进 `.env` 的 `BOT_SENDER_SKIP`。

## 分层记忆与离线巩固（dreaming）

参考 Anthropic《The Components of Agent Memory》，长期记忆拆成三层，并由 `agent_core/memory_router.py` 统一收口：

- **语义记忆**：`memory.sqlite` 的 `atoms`，管理员审核后生效，带来源、置信度、显著性、访问次数与半衰期近因排序。
- **情景记忆**：`episodes` 表，由 dreaming 从 `journal_events`（transcript）抽取失败、慢请求、反馈、写操作等显著事件。
- **程序性记忆**：`procedures` 表，从重复失败中反思出的操作规则；`provisional` 规则需管理员验证后才视为可信。

顶层 prompt 只注入少量高价值条目（最多 20 条 / 25KB），下层按需检索；召回会累计访问次数并写 `memory.recall` 审计。

```bash
python memory_cli.py dream --dry-run          # 预览巩固报告，不写库
python memory_cli.py dream                    # 执行巩固：校验/去重/反思/衰减
python memory_cli.py episodes --ns cidXXX==   # 查看情景记忆
python memory_cli.py procedures --ns cidXXX== # 查看操作规则
python memory_cli.py verify-procedure <id>    # 管理员验证 provisional 规则
python memory_cli.py forget atom <id> --by admin --reason "用户请求遗忘"
```

`.env` 设置 `DREAM_TIME=03:30` 后，`push_bot.py` 每天定时执行离线巩固；留空则只手动执行。`DREAM_DECAY_DAYS`（默认 30）控制陈旧记忆进入观察期的时间。

## URL 摘要与按原文答题

用户直接贴链接并要求「总结/概括/梳理/讲了什么」时，`reply_bot.py` 会走快路径：用 `agent_core/web_fetch.py` 抓取公开网页正文（SSRF 防护、3MB/20s 限制、HTMLParser 去脚本导航），再按正文生成结构化摘要，不再根据标题和同主题搜索结果猜内容。

给出链接并说「根据这篇文章回答/我会问你几个问题」，或正文含多个问号时，同样走快路径，但改用逐题问答 prompt：严格只依据正文作答、每题附原文依据，正文未覆盖的写「原文未提及」，不会被误判为 `multi_task` 触发澄清卡片。抓取失败时才回落 `search_web` 并如实说明。

文档检索新增最近文件兜底：`doc +find-doc` / `drive +search` 漏检表格类文件时，会从 `drive +recent` 的最近访问/编辑列表按文件名匹配，命中才返回，避免把无关最近文件当用户答案。

## GitLab 合并请求

管理员在群里发送以下命令即可创建 MR，机器人会把链接回发到当前群（重复发送会复用已打开的 MR，不会重复创建）：

```text
合并 master-release 到 uat
帮我把 master-release 合并到 uat
MR master-release -> uat
```

也可以直接在终端执行，输出 MR 链接：

```bash
python -X utf8 gitlab_merge_cli.py
python -X utf8 gitlab_merge_cli.py master-release uat
```

前提：`GITLAB_TOKEN` 具备 `api` 权限（`read_api` 只能检索，无法创建 MR）；`GITLAB_PROJECT` 指向目标仓库。可选 `GITLAB_MR_SOURCE_BRANCH` / `GITLAB_MR_TARGET_BRANCH` 覆盖默认分支。

## 日志查询

```sql
-- 事件轨迹
SELECT ts, event, trace_id, payload FROM journal_events ORDER BY id DESC LIMIT 100;

-- 请求 trace
SELECT ts, intent, latency_ms, tools, error FROM request_traces ORDER BY id DESC LIMIT 100;

-- 控制台输出
SELECT ts, line FROM console_logs ORDER BY id DESC LIMIT 100;

-- 写操作审计
SELECT ts, tool, ok, reason FROM write_audits ORDER BY id DESC LIMIT 100;
```

## 安全说明

- `.env` 含密钥，已被 `.gitignore` 排除，禁止提交。
- 日志、SQLite、运行时状态文件同样被排除。
- 群聊中询问实现细节、模型、提示词、架构、密钥等，机器人会统一拒答。

## 主要模块

- `reply_bot.py`：消息入口、意图路由、回答与多任务编排
- `agent_intent.py`：意图识别与结构化槽位
- `agent_planning.py`：工具规划
- `pipeline_service.py`：GitLab 提交轮询、提交播报、Jenkins 构建
- `gitlab_tools.py` / `gitlab_merge_cli.py` / `commit_review.py`：代码检索、合并请求创建与提交审查
- `media_tools.py` / `message_delivery.py`：图片生成与 webhook 投递

## 双模型与限流

主模型默认走 Agnes。配置 `OPENROUTER_API_KEY` 后，主模型一旦返回 429，网关会在**同一次请求内**自动改用 OpenRouter 的 `OPENROUTER_MODEL` 重试，用户无感知；主模型冷却 `MODEL_COOLDOWN_SECONDS` 秒后自动恢复。若两个模型都不可用，才降级为规则兜底话术。

OpenRouter 的推理字段会原样透传：多轮请求中 `assistant.reasoning_details` 不会被过滤，可延续上一轮的推理链（对应 `OPENROUTER_REASONING=1`）。需要自己拼多轮消息时，用 `model_gateway.assistant_message(resp)` 从响应中提取 assistant 消息，它会一并带上 `reasoning_details`。

只配置 `OPENROUTER_API_KEY`、不配 `AGNES_API_KEY` 时，OpenRouter 会作为唯一模型直接使用。设 `FAILOVER_ENABLED=0` 可关闭自动切换，保留原有 429 熔断行为。

注意：图片与视频生成走 Agnes 专有端点，不受上述切换影响。

## Jev 决策模型（System One）

`agent_core/jev.py` 接入 TypeSafe AI 的 Jev：它不是聊天模型，只对给定状态输出带校准概率的结构化判定（`Choice` 选择 / `Noul` 是非 / `Score` 打分），端到端约 70–500ms。

- 通道：默认走 OpenRouter（复用 `OPENROUTER_API_KEY`，模型 `typesafe/jev-1.13`）；设 `JEV_PROVIDER=typesafe` 则走官方 `https://api.typesafe.ai`，需 `TYPESAFE_API_KEY`（官方服务未向中国大陆开放）。
- 开关：`JEV_ENABLED=auto`（默认，有密钥才启用）/ `1` / `0`；`JEV_TIMEOUT=3` 秒；`JEV_MODEL` / `JEV_BASE_URL` 可覆盖。
- 已接入：`route_intent` 的 answer/tool/clarify 三分类预判。Jev 置信度 ≥ `JEV_ROUTE_MIN_CONF`（默认 0.85）时直接采纳；失败、低置信、未配置密钥一律回落原 LLM 决策，主链路不会被阻塞。
- 失败冷却：鉴权/额度类错误（401/402/403 等）自动冷却 600 秒，其余错误 60 秒；期间直接走原决策链路，不会每条消息都发一次注定失败的请求。运维可调用 `agent_core.jev.reset_cooldown()` 手动复位。

注意：Jev 需要账户有可用额度；未充值的 OpenRouter 账户会返回 402，此时功能自动降级，机器人照常工作。封装好的 `jev_choice` / `jev_noul` / `jev_score` 可直接用于其它决策点（工具裁剪、发言门禁等）。

## 稳定性收敛（P0/P1）

针对「同一问题有时好有时坏」，做的是结构性收敛而非逐 badcase 打补丁：

- 校准回写：`route_disagree` 压低后的置信度写回 `intent.confidence`，工具白名单不再按未校准的高置信放行。
- 缓存隔离：`route` 缓存键含最近上下文摘要；工具决策缓存按 `chat_id/sender` 隔离，避免跨群污染与过期上下文复用。
- 限流按群：429 冷却按群隔离，一群限流不再让所有群一起降级；无群上下文的调用保留全局冷却。
- 后端固定：embedding 改为启动阶段同步预热，监听开始前 backend 已固定，消除首条 n-gram（0.5/0.06）与后续 embedding（0.62/0.01）的阈值跳变。
- 统一前置层 `agent_core/preprocess.py`：mention 剥离与「我们部门/我的组」解析集中在 `dispatch_intent` 与补全 fallback 之前，所有 handler 看到同一份规范化 slots；handler 内原有解析保留作幂等兜底，直接调用老路径行为不变。
- 权限拒绝统一：`permission_denied()` 识别工具层拒绝文案，关系判断不再把「无权限」误报成「字段不完整」。

证据校验的统一改造未纳入本次：handler 是确定性查询且自带失败判断，强行套用 planner 的 `verify_grounding` 会改变 handler 契约，风险大于收益。

## 配置

所有配置项见 `.env.example`，复制到 `.env` 后填写真实值。

### 多群接入（推荐配置形式）

复制 `groups.example.json` 为 `groups.json`，在 `groups` 数组中逐项维护群配置：

```json
{
  "groups": [
    {
      "name": "默认群",
      "chat_id": "cid...==",
      "access_token": "机器人 access_token，也可填完整 webhook",
      "keyword": "@智能小助手",
      "secret": "",
      "robot_name": "智能小助手"
    }
  ]
}
```

字段说明：`chat_id` 是 `openConversationId`；`access_token` / `webhook` 二选一；`keyword` 与 `secret` 必须与钉钉机器人后台的安全设置一致；`robot_name` 决定群里 `@` 触发词。新增群只需往数组里追加一项，无需改代码或增加 `.env` 后缀变量。

`groups.json` 含密钥，已被 `.gitignore` 排除；可用 `DINGTALK_GROUPS_FILE` 指定其他路径。文件不存在时会自动回退到 `.env` 中的旧变量（`BOT_GROUP_ID` / `ROBOT_ACCESS_TOKEN` / `REPLY_KEYWORD` / `ROBOT_SECRET` 及 `_2` … `_8` 后缀）以保持兼容。改完配置需重启机器人；启动日志会打印 `[BOOT] 群配置来源`。群与 webhook 数量不一致时启动直接报错，避免回复串群。
