# ding-bot

钉钉群 AI 助手。支持群聊问答、文档/群消息检索、GitLab 代码问答、提交审查与自动构建、图片/多图生成、多任务 Plan-and-Solve 等能力。

## 环境要求

- Python 3.11+
- Windows / Linux 均可（默认按当前部署环境配置）

## 启动

```bash
pip install -r requirements.txt
cp .env.example .env   # 填写真实配置
python -X utf8 -u reply_bot.py
```

运行后可通过 `health.json` 查看心跳，日志写入 `reply_bot.out.log` / `reply_bot.err.log`。

## 测试

```bash
python -m pytest -q
```

真实钉钉环境集成测试默认跳过，需要设置：

```bash
# PowerShell
$env:RUN_REAL_ORG="1"
python -m pytest -q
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
- `gitlab_tools.py` / `commit_review.py`：代码检索与提交审查
- `media_tools.py` / `message_delivery.py`：图片生成与 webhook 投递
- `tests/`：离线回归测试

## 配置

所有配置项见 `.env.example`，复制到 `.env` 后填写真实值。
