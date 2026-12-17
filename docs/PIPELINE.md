# 六阶段裁决（P2 阶段抽取）

**一句话**：一轮对话只经过六个阶段，每个阶段返回一个 `Decision`；`reply_bot` 的主链只剩
「取事件 → 走阶段 → 发结果」，发送仍然只有 `app.agent_core.turn.compose_turn` 一个出口。

对应 `AGENTS.md` 的 I1（单出口）、I2（覆盖必达）、I3（故障必告）、I5（快路径不越权）。

---

## 1. 阶段与归属

| # | 阶段 | 入口 | 只回答的问题 | 纯裁决位置 |
|---|---|---|---|---|
| 1 | 准入 | `reply_bot._stage_admission` | 这条消息要不要进管线？是不是固定命令？ | `app/agent_core/pipeline/admission.py` |
| 2 | 意图 | `reply_bot._stage_intent` | 用户到底要什么？置信度够不够？ | `app/agent_core/intent_admission.py` + `intent_layer` |
| 3 | 计划 | `reply_bot._stage_plan` | 走哪条确定性路径 / 工具计划？ | `app/agent_core/pipeline/plan.py` + `fast_path.py` |
| 4 | 覆盖 | `reply_bot._stage_coverage` | 每个子诉求都答了吗？ | `app/agent_core/delivery/coverage.py` |
| 5 | 发送 | `reply_bot._stage_compose` | 图片/视频/缓存之后，正文发什么？ | `app/agent_core/turn.compose_turn` |
| 6 | 降级 | `app/agent_core/pipeline/degrade.py` | 模型挂了该说什么？ | `decide_failure()` |

主链 `_handle_event_impl` 只做三件事：

```python
ctx = _TurnState(...)                       # 取事件
for stage in (_stage_admission, _stage_intent, _stage_plan,
              _stage_coverage, _stage_compose):
    decision = await stage(ctx)             # 走阶段
    if decision.action == REPLY:
        await ctx.reply(decision.answer, decision.tag)   # 发结果
        return
    if decision.action == STOP:
        return
```

`Decision` 的四种动作（`app/agent_core/pipeline/decision.py`）：

| action | 含义 | 谁执行 |
|---|---|---|
| `continue` | 交给下一阶段 | 主链 |
| `reply` | 答案已确定 | 主链 → `ctx.reply` → `_send_turn_answer` → `compose_turn` |
| `stop` | 已有旁路发送（固定命令/卡片）或有意静默 | 主链直接返回 |
| `degrade` | 降级结果，发送必须带异常说明（I3） | 主链 |

> 阶段里仍会有 I/O（查人、查构建、调模型），因为 handler 本身既判断又执行。
> 这里的「纯」指**裁决纯**：阶段只产出 `Decision`，不自己发消息；可纯化的判断
> （准入分类、快路径顺序与准入、异常话术）已经全部下沉到 `app/agent_core/pipeline/`，
> 并且有用例禁止它们导入 `reply_bot` 或调用 `send_reply`。

---

## 2. 为什么这样拆

拆分前：`_handle_event_impl` 594 行、105 个 `if`，判断散落在同一条 if 链里，
新增一个 handler 时没有人知道该把判断放哪，于是同类判断不断出现副本（AGENTS.md §0）。

拆分后：

- 准入类判断集中在 `_stage_admission`，意图类集中在 `_stage_intent`，其余同理；
- 快路径的「顺序 + 能不能跑」只在 `pipeline.plan.eligible_fast_paths` 一处裁决（I5）；
- 模型异常的分类与对外话术只在 `pipeline.degrade` 一处：
  `decide_failure`（主链裁决）/ `error_text`（已知原因字符串 → 话术）/
  `failure_text`（异常 → 话术，非模型链路返回空串，供子任务与创作类复用）；
  任何模块不得自拼 `MODEL_ERROR_ANSWER` 模板（I3）；
- 覆盖只有 `coverage` 一个入口（I2）：`resolve_gap_items`（缺口是什么）、
  `gap_count`（补答后还剩几条没覆盖，`render.ensure_answer_complete` 只用它比较补答前后）；
  `render` 不再接收遗留的 `fallback_sub_questions`，也不再自己调 `verify_task_completion`；
- 发送仍只有 `compose_turn` 一个出口（I1）。

---

## 3. 守卫

`tests/test_pipeline_phases.py` 守住架构边界（不看话术）：

- `_handle_event_impl` ≤ 5 个 `if`、≤ 45 行；
- 五个阶段函数存在且是协程，主链引用全部阶段；
- `app/agent_core/pipeline/*` 不得导入 `reply_bot`、不得调用 `send_reply` / `compose_turn`；
- `Decision` 构造契约、准入矩阵、快路径准入、降级话术矩阵。

`tests/test_ownership_guards.py` 守住两条唯一归属：

- 覆盖：`render.ensure_answer_complete` 无 `fallback_sub_questions` 参数、
  函数体内不得直接调用 `verify_task_completion`、补答有效性走 `coverage.gap_count`；
- 话术：除 `pipeline/degrade.py` 外任何模块不得出现 `MODEL_ERROR_ANSWER.format(`，
  `reply_bot` 里不得重新声明 `RATE_LIMIT_ANSWER` / `MODEL_ERROR_ANSWER` / 通用兜底文案。

`tests/test_p1_replay_equivalence.py` 继续守住对外行为：同一份黄金录音重放后，
发送条数/内容/工具调用/异常与基线逐字一致。

---

## 4. 新增能力时放哪里

| 你要加的东西 | 放哪 | 不要做什么 |
|---|---|---|
| 一个新的确定性命令 | `_stage_admission` + 对应 handler | 不要在意图阶段或发送阶段再判一次 |
| 一条新的快路径 | `fast_path.FAST_PATHS` **和** `pipeline.plan.FAST_PATH_ORDER` | 不要在 handler 里自带「要不要执行」 |
| 一个新的模型异常话术 | `pipeline.degrade`（`decide_failure` / `error_text` / `failure_text`） | 不要在任何分支里自己 `.format(MODEL_ERROR_ANSWER, ...)` 或写 `if "429" in str(e)` |
| 一个新的子诉求补答规则 | `delivery.coverage`（`resolve_gap_items` / `gap_count`） | 不要在 handler 里再写分句正则，也不要在 `render` 里自调 `verify_task_completion` |
| 一个新的发送旁路 | 先问「能不能走 `compose_turn`」 | 不要直调 `send_reply` |

---

## 5. 验证

```powershell
python -X utf8 -m pytest tests/test_pipeline_phases.py -q
python -X utf8 -m pytest tests/test_p1_replay_equivalence.py -q
python -X utf8 tests/run_verified.py --kinds unit
python -X utf8 -m pytest tests --ignore=tests/properties -q
```
