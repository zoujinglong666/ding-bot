# 执行日志面板 v2 设计（深色控制台 · 视觉/交互/诊断全升级）

日期：2026-12-26
状态：已确认

## 目标

在保持**只读本地日志**、**单文件前端**（`evals/execution_log_panel.html`）与
**零构建/零外部依赖**的前提下，将执行日志面板升级为：

1. 具备全局观测指标的深色运维控制台；
2. 支持服务端多维筛选、排序与分页的 trace 浏览器；
3. 以 Tab 分区（概览 / 工具循环 / 时间线 / 原始数据）组织的详情页；
4. 具备阶段耗时占比、模型调用表、瀑布时间线、跨 trace 对比、自修复中心与导出的诊断工具。

## 非目标

- 不引入前端构建链或外部 CDN；
- 不提供任何写操作入口（不写库、不发消息、不操作业务）；
- 不改变现有 SSE 实时推送、运行中 trace、自修复只读约束与反馈接口。

## 架构与数据流

```
浏览器 /logs (单文件 HTML/JS/CSS)
  ├─ GET /api/logs/traces?q&limit&offset&status&intent&tool&window&sort
  │     → {traces, total, has_more, summary, facets}
  ├─ GET /api/logs/trace/{id}
  │     → {meta, stats, model_calls, stages, diagnosis, tool_loops, events, console, self_repair}
  ├─ GET /api/logs/compare?base=&candidate=
  │     → {base, candidate, deltas}
  ├─ GET /api/logs/stream  (SSE，保持不变)
  └─ GET /api/self-repair?limit=N (自修复中心)

sqlite agent_logs.sqlite (mode=ro)
  ├─ request_traces  → 列表/概览/筛选
  ├─ journal_events  → 事件/模型调用/答案/自我修复快照
  └─ console_logs    → 控制台日志兜底与展示
```

### 后端扩展（`evals/answer_dashboard.py`）

- 保留 `_load_log_traces(limit=80, query="") -> list[dict]` 兼容签名。
- 新增页面查询函数 `_load_log_page(limit, offset, query, status, intent, tool, window_minutes, sort)`：
  - 服务端筛选：状态（`all/running/error/warn/ok/slow/tool_fail`）、意图、工具、时间窗
    （`all/15m/1h/24h/7d`）、关键词（trace/问题/答案/意图/发送人）；
  - 排序：`newest`（默认）/`latency`/`failures`；运行中 trace 置顶；
  - 分页：`limit <= 500`、`offset >= 0`，返回 `total` 与 `has_more`；
  - 汇总 `summary`：total、running、ok、warn、error、slow、success_rate、
    avg_latency_ms、p95_latency_ms、tool_failures、tool_calls、model_calls、
    model_failures、tokens_total、tokens_avg；
  - `facets`：当前时间窗内出现过的 intent 与 tool。
- 详情新增：
  - `model_calls`：每次 `model.called` 的结构化条目（序号、用途、模型、耗时、Token、
    是否成功/可选/取消、错误、开始时间与偏移）；
  - `stats` 增加 `total_tokens`、`model_ms`、`model_failures`；
  - `stages`：`[{stage, name, ms, percent}]`（阶段耗时占比）。
- 新增 `_compare_traces(base_id, candidate_id)` 与 `/api/logs/compare`：
  - 返回两侧摘要及 `deltas`（耗时、Token、模型轮次、工具调用/失败、阶段差值、
    工具变化、诊断变化）。
- 所有查询只用 `mode=ro`；坏参数回退默认值；缺库/缺表返回空结果而非 500。

### 前端信息架构

- 顶部命令栏：品牌、全局搜索（`/`）、时间窗、实时状态、暂停/刷新、自修复中心入口。
- 左侧栏：状态筛选（全部/运行中/异常/慢/工具失败，带计数）、意图/工具/排序筛选、
  trace 卡片（状态边条、短 ID、时间、两行问题、意图/耗时/工具/失败/Token 徽标）、
  「加载更多」、快捷键提示。
- 主区：
  - 吸顶头部：trace ID、状态、元信息、操作（复制链接/答复、导出 JSON/Markdown、
    设为对比基准/查看对比）；
  - 概览 Tab：KPI 卡片、阶段耗时占比条、诊断结论、自修复摘要；
  - 工具循环 Tab：成功/失败筛选、耗时条、参数/结果/失败原因/建议；
  - 时间线 Tab：瀑布条（offset + latency）、类型筛选、搜索、错误快速定位、
    事件详情与原始 payload；
  - 原始数据 Tab：控制台日志（搜索/复制）、元数据与事件 JSON。
- 自修复中心：右侧抽屉，列出 `/api/self-repair` 记录，按严重度/关键词筛选，
  点击跳转对应 trace。
- 跨 trace 对比：基准 trace（URL `base`）与当前 trace 并排展示指标差值与阶段差值。
- URL 状态：`trace`、`tab`、`view`、`base`；重绘保留展开项/Tab/滚动位置。
- 视觉：仅深色主题，统一设计 token（表面层级、边框、语义色、间距、字体阶梯），
  克制动效并尊重 `prefers-reduced-motion`。

### 错误处理与安全

- 列表/详情请求失败保留旧内容并显示可重试提示；过期响应通过请求序号/AbortController 丢弃。
- 导出使用 Blob 客户端下载；剪贴板失败给出降级提示。
- 所有文本经 `esc()` 转义；不拼接未转义 HTML；不加载外部资源。
- SSE 断开自动回退轮询（保持现有 5 秒兜底 / 15 秒兜底逻辑）。

## 测试与验收

- 后端单测（`tests/test_log_panel_v2.py` 与既有 `tests/test_diagram_and_trace_panel.py`）：
  - 列表筛选/排序/分页/时间窗、汇总与 facets 计算；
  - 详情 `model_calls`、`stages` 占比、Token 统计；
  - 对比接口与坏参数/缺库/缺 trace；
  - 所有 API 路由冒烟（aiohttp TestClient）；
  - 现有测试标记与结构兼容。
- 现有 `tests/test_diagram_and_trace_panel.py` 全绿；全量 pytest 无新增失败
  （离线既有 28 个失败集与 clean HEAD 一致）。
- 文档：更新 `AGENTS.md` §6 与 `PROJECT_GUIDE.md`。
