# 回放器（record / replay / diff / audit）

> 目的只有一个：**让「重构没有改变行为」这件事可以被证明，而不是被相信。**

`reply_bot._handle_event_impl` 是 600 行、100+ 分支的控制流。抽 `Turn`、收敛发送出口、
把覆盖判定上移——这些改动都无法靠 code review 判断等价。回放器把真实回合的
**不确定性边界**录成文件，重放时原样注入，于是同一份输入跑两遍必须产出同一份输出。

---

## 1. 它录什么、不录什么

只录**无法确定性重算**的东西：

| 类型 | 边界 | 为什么必须录 |
|---|---|---|
| `turn` | `reply_bot.handle_event` | 回放的起点：事件 + 问题 |
| `model` | `model_gateway._Completions.create` | 模型输出不可复现 |
| `tool` | `reply_bot._run_tool_impl` | 通讯录/文档/构建等外部事实 |
| `send` | `reply_bot.send_reply`、`message_delivery.send_reply` | 对外可观测结果 |
| `route` | `reply_bot.semantic_route` | 依赖 embedding，换机器会变 |

**不录**确定性函数：意图契约、覆盖判定、文案拼接、去重。它们的等价性正是回放要证明的对象。

边界的唯一定义在 `app/agent_core/replay/seams.py`。新增一类外部依赖时，只在那里登记一次，
`recorder` 与 `player` 都会自动覆盖——不允许在两边各写一份。

---

## 2. 三个部分

```
app/agent_core/replay/
  cassette.py   录音文件（JSONL，一行一条，可追加、可 diff、可进 git）
  seams.py      不确定性边界的唯一登记表
  wire.py       边界的线上格式：请求怎么落成 JSON、响应怎么还原成对象（录/放共用）
  recorder.py   录音：只包边界函数，卸载后恢复原函数
  player.py     放音：不联网、不真发；录音里没有的调用写入 unmatched
  runner.py     用同一个 handle_event 重放（另写执行链 = 第二个执行器，禁止）
  diff.py       基线 vs 现状：发送/工具/异常/未录音调用逐项比
  audit.py      历史日志审计：不录音也能查「确认了却没有动作」
  cli.py        python -m app.agent_core.replay replay|diff|audit|record
```

### 三条硬规则

1. **不联网、不真发**：`send` 只记录调用并返回成功。
2. **录音里没有的调用不能静默通过**：进 `unmatched`，`diff` 升级为 `unrecorded_interaction`（阻断）。
3. **同一请求优先匹配同一响应**（按请求指纹），匹配不到才按顺序取，并记 `request_drift`。

---

## 3. 怎么用

### 3.1 录真实回合

```powershell
# .env 或命令行
$env:REPLAY_RECORD = "evals/replay/2026-12-16.jsonl"
python -X utf8 -u -m app.runtime.reply_bot
# 每个回合的模型/工具/发送/路由会即时追加到该文件；去掉变量重启即停止
```

录音文件是本机的真实对话内容，**默认不要提交**（`evals/replay/` 已按需自行管理）。

### 3.2 回放

```powershell
python -X utf8 -m app.agent_core.replay replay --cassette evals/replay/2026-12-16.jsonl `
                                            --out evals/replay/baseline.json --strict
```

- 自动把 `AGENT_STATE_DIR` 指到临时目录：不读写生产库；
- 打印「现在是哪段代码、会发出什么」；
- 有 `unrecorded_interaction` / `replay_error` 时退出码为 1。

### 3.3 差分（重构前后）

```powershell
# 重构前
python -X utf8 -m app.agent_core.replay replay --cassette x.jsonl --out baseline.json
# 重构后
python -X utf8 -m app.agent_core.replay replay --cassette x.jsonl --out candidate.json
python -X utf8 -m app.agent_core.replay diff --baseline baseline.json --candidate candidate.json
```

阻断项（退出码 1）：`answer_changed` / `send_count_changed` / `chat_target_changed` /
`tool_calls_changed` / `error_changed` / `unrecorded_interaction`。
提示项：`request_drift` / `replay_mismatch`。

### 3.4 历史审计（不需要录音）

```powershell
python -X utf8 -m app.agent_core.replay audit --since 2026-12-15
python -X utf8 -m app.agent_core.replay audit --traces tb4ae9122,t1c758925 --json
```

审计三条不变量（都只读事件序列，不猜语义）：

- **I1 单出口**：一轮对话最多一条 `turn.answered`；
- **I1 有问必答**：有 `turn.started` 却没有答复 → `turn_without_answer`（warn：管理员 `/` 命令也会被过滤）；
- **I6 承诺必有状态**：答复是在问用户「要不要执行」（措辞取自 `pending_action.CONFIRM_PREFIX`，
  与 `confirm_question()` 共用同一份，不另造词表）却没有同 trace 的 `write.pending`
  → `confirmation_without_pending`（blocking）；
- **I6 结果侧**：答复是「现在没有待确认的操作」（`pending_action.NO_PENDING_ANSWER`）
  → `ack_without_pending`（warn：也可能是用户随口确认）。

2026-12-16「确认要在当前群艾特所有人吗？」→ 用户回「确认」→「现在没有待确认的操作」
就是 I6 违规；实跑复核：

```powershell
python -X utf8 -m app.agent_core.replay audit --traces tb4ae9122,t1c758925
# tb4ae9122 -> confirmation_without_pending (blocking)
# t1c758925 -> ack_without_pending (warn)
```

注意：事故原话里**没有**「回复「确认」执行」这行提示（那是模型自己拼的），
所以判据必须用 `CONFIRM_PREFIX` 而不是提示语（见 `docs/PITFALLS.md` 坑 24）。

---

## 4. 它证明了什么、没证明什么

**证明**：给定同一批外部输入（模型/工具/路由/发送），改动前后的代码产出相同的对外行为。
这正好覆盖 P1「抽 Turn、收敛发送」的风险面。

**没证明**：

- 模型换了、提示词改了之后答案仍然正确——那是答案级评测（`evals/answer_eval.py`）的事；
- 数据库里没发生过的输入路径——所以录音要覆盖真实长尾（多任务、写确认、模型失败、澄清）；
- 并发/多 worker 的时序问题——回放是单进程串行；
- 回放库里的 `turn.answered` 采样：发送被 `player` 拦在 `reply_bot.send_reply` 之外，
  `TURN_ANSWER` 不会被填，因此**I1 的日志级审计要用线上库跑 `audit`**，不是回放库。

---

## 5. 踩过的坑（都已在这里处理）

| 现象 | 根因 | 处理 |
|---|---|---|
| 同一个问题回放第二次直接被拒 | `_route_question_hits` 是「同一问题反复路由」的防抖计数 | `runner._reset_runtime_state` 按回合清零 |
| 第二次回放走了 `[REPLY][CACHE]` | FAQ 缓存把上一轮的答案缓存了 | 同上：清 `CACHE`（`TTLLRUCache.clear`） |
| 测试把日志写进生产库 | `python -m pytest` 的 `argv[0]` 是 `site-packages/pytest/__main__.py`，旧判定漏了 | `state_paths._is_test_process` 增加该入口 + `PYTEST_CURRENT_TEST` |
| replay 时私聊路径没生效 | 私聊会话要在 `dm_entry` 里登记 | `runner._register_dm` 按录音的 `dm` 标记登记 |
| 群白名单把回放挡掉 | 生产只监听白名单群 | `runner._groups_open` 临时放开并在退出时还原 |
| audit 漏掉事故原话 | 判据用「回复「确认」执行」，而模型自问的确认句没有这句提示 | 改用 `pending_action.CONFIRM_PREFIX`（与 `confirm_question` 同源）+ 结果侧 `NO_PENDING_ANSWER` |
| CLI 回放读写了生产挂起项 | `app.agent_core.replay` 包初始化就导入 audit → 构造 `pending_action` 的 StateDict，状态路径被钉死在导入那一刻 | `__init__` 里 `audit` 改为惰性导出；CLI 先 `_isolate_state` 再 import |
| 同一份代码回放却每个回合都 `request_drift` | `_recorded_sends` 窗口取反（turn 记录在回合结束后才写） | 窗口改为 `(上一个 turn, 本 turn)` |
| 模型故障回合的后续提示词漂移 | player 把录制的异常改写成 `RuntimeError`，`_model_error_brief` 于是换了话术并写进 history | `_recorded_error` 还原内建异常类型 |

---

## 6. P1 发送收敛：已冻结的黄金夹具

```text
tests/fixtures/replay/p1_turns.jsonl    # 重构前录的 6 个回合（脚本化模型 + 假工具 + 成功投递）
tests/fixtures/replay/p1_baseline.json  # 重构前代码重放出的基线
tests/replay_fixtures.py                # 重新录制（仅在故意改变对外行为时）
tests/test_p1_replay_equivalence.py     # 回归：重放结果必须与基线逐字一致
```

录制脚本会替换模型网关、工具执行器与传输层：**不联网、不发群消息**。
`turn` 的覆盖范围：普通答复、实现细节拒答（无模型调用）、多任务 + 工具、
模型故障告知（I3）、澄清。回合外路径（定时提醒、卡片回调、工作记录导出、
构建播报）无法经 `handle_event` 触发，由 `tests/test_single_send_exit.py`
的 AST 守卫与各自单测覆盖。

复核命令：

```powershell
python -X utf8 -m app.agent_core.replay replay --cassette tests/fixtures/replay/p1_turns.jsonl `
    --out $env:TEMP\after.json --strict
python -X utf8 -m app.agent_core.replay diff --baseline tests/fixtures/replay/p1_baseline.json `
    --candidate $env:TEMP\after.json
```

`diff` 必须零阻断项。`request_drift` 只是 warn：提示词变更不影响 P1 保护的对外行为，
但录制环境（`.env` 的模型名、`product_links.json`）与回放环境不一致时也会出现，
属于环境噪声而非代码差异。
