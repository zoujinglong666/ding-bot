# 评测夹具说明

- `answers_20261208.jsonl`：答案级评测夹具（真实事故答复脱敏整理）。
- `task_records_synthetic.jsonl`：任务级评测**合成参考夹具**（50 条，与 `evals/task_cases.json`
  一一对应）。它由人工按记录契约构造（工具调用全部成功、无失败、延迟/token 为等差取值），
  只用于验证 `evals/task_eval.py` 的评分与门禁链路，**不是**生产运行采集记录，
  不能作为模型在线效果的证据；真实采集应从 `agent_logs.sqlite` 的
  `request_traces` / `journal_events` / `console_logs` 由评测侧另行导出。
