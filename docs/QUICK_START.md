# 钉钉 AI 助手 · 小白部署指南

> 目标：拉完代码，按本文填几处配置，就能让机器人在钉钉群里 @ 回复，并（可选）把禅道 bug 自动交给 CodeBuddy 修复。
> **全程不需要改 Python 代码，只改配置文件。**

## 0. 先搞清楚两件事

- 机器人通过 **DWS（dingtalk-workspace-cli）** 收发钉钉消息，不是普通 webhook 反向调用。所以必须装 Node + DWS CLI 并登录。
- 配置全部放在 **`.env`**（模型、账号、开关）和 **`groups.json`**（要接入哪些群）。这两个文件都已被 `.gitignore` 排除，**不会被提交**，可以放心填密钥。

## 1. 环境准备

| 依赖 | 版本 | 检查命令 |
|---|---|---|
| Python | 3.11 推荐（3.10+） | `python --version` |
| Node.js | 任意 LTS 版本 | `node -v` |
| DWS CLI | `dingtalk-workspace-cli` | `dws --version` |

安装 DWS CLI 并完成登录：

```bash
npm install -g dingtalk-workspace-cli
dws login        # 按 CLI 提示扫码登录；如命令不同，以 CLI 帮助为准
```

验证登录成功：

```bash
dws contact user get-self -f json
```

能返回自己的信息就说明 DWS 可用。这条命令后面还会用来查你的 openDingTalkId。

## 2. 拉取代码并安装 Python 依赖

```bash
git clone <仓库地址>
cd dingtalk-ai-bot
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
```

> `fastembed` / `typesafe-sdk` 是可选依赖，加载失败会自动降级，不影响启动。

## 3. 配置群（groups.json）

复制样例并修改：

```bash
cp groups.example.json groups.json
```

每个群**至少要填两项**：`chat_id`（群的 openConversationId）和 `access_token`（群机器人 webhook 的 token）。

```json
{
  "groups": [
    {
      "name": "测试群",
      "chat_id": "cidxxxxxxxxxxxxxxxxxxxx==",
      "access_token": "从群机器人 webhook 里复制 access_token= 后面那串",
      "keyword": "@智能小助手",
      "secret": "",
      "robot_name": "智能小助手"
    }
  ]
}
```

- `access_token`：钉钉群 → 群设置 → 智能群助手 → 添加自定义机器人 → 复制 webhook 中 `access_token=` 后面的部分。
  - 安全设置选「自定义关键词」：`keyword` 必须与其中一个关键词一致。
  - 安全设置选「加签」：把 `SEC` 开头的密钥填进 `secret`。
- `chat_id`（openConversationId）：第一次不知道可以先不建 `groups.json`，改用第 4.2 节的最小配置启动；在群里 @ 一下机器人后，日志或 `agent_logs.sqlite` 里会出现 `conversation_id`，把它填回来即可。
- 要接多个群，就在 `groups` 数组里继续加对象（最多 8 个）。

> 不建 `groups.json` 时，程序会退回 `.env` 里的 `ROBOT_ACCESS_TOKEN` 兼容模式（只支持默认群）。

## 4. 配置 .env（核心）

```bash
cp .env.example .env
```

用记事本打开 `.env`，按下面填。**没列出的项全部保持默认，不要动。**

### 4.1 必填项

| 变量 | 示例 | 怎么获取 | 作用 |
|---|---|---|---|
| `AGNES_API_KEY` | `sk-xxx` | Agnes AI 平台（`apihub.agnes-ai.com`）申请 | **启动硬校验**，没填直接退出；视频生成用（生图已改走 SenseNova） |
| `SENSENOVA_API_KEY` | `sk-xxx` | 商汤日日新开放平台申请 | 图片理解 + 文生图共用；生图、看图都需要 |
| `LLM_API_KEY` | `sk-xxx` | [硅基流动控制台](https://cloud.siliconflow.cn/account/ak) | 对话主模型 |
| `ADMIN_OPEN_DINGTALK_IDS` | `xxx;yyy` | 见下方 | 管理员权限（文档/日程/禅道/私聊入口） |
| `ADMIN_NAMES` | `张三;李四` | 钉钉显示名 | 管理员姓名匹配 |

`LLM_BASE_URL`、`LLM_MODELS`、`LLM_MODEL` 已填好默认值（硅基流动），不用改。
`OWNER_OPEN_DINGTALK_IDS` / `OWNER_NAMES` 留空时，默认取第一个管理员。

**获取自己的 openDingTalkId：**

```bash
dws contact user get-self -f json
# 或按姓名查别人：
dws contact user search --query "张三" -f json
```

返回结果里的 `openDingtalkId` 字段就是要填进 `ADMIN_OPEN_DINGTALK_IDS` 的值（以实际返回的大小写为准）。

### 4.2 最小可跑配置（先跑通聊天）

```env
AGNES_API_KEY=sk-xxxx
LLM_API_KEY=sk-xxxx
ROBOT_ACCESS_TOKEN=你的群机器人access_token
REPLY_KEYWORD=@智能小助手
ADMIN_NAMES=张三
ADMIN_OPEN_DINGTALK_IDS=你的openDingtalkId
OWNER_DM_ENTRY=1
DM_COMMAND_PREFIX=/
```

### 4.3 可选功能（按需开，不开不影响基本聊天）

| 功能 | 要配置的变量 | 备注 |
|---|---|---|
| GitLab 提交播报 / MR | `GITLAB_BASE_URL`、`GITLAB_PROJECT`、`GITLAB_TOKEN`、`GITLAB_BRANCH` | 不填 `GITLAB_TOKEN` 就不启动播报 |
| Jenkins 构建查询 | `JENKINS_BASE_URL`、`JENKINS_USER`、`JENKINS_API_TOKEN`、`JENKINS_JOB_URL` | |
| 联网搜索 | `TAVILY_API_KEY` | |
| 图片上传 | `IMGBB_API_KEY` | |
| 审批到达通知 | `APPROVAL_NOTIFY_ENABLED=1`、`APPROVAL_NOTIFY_SECONDS=300` | 默认开，推管理员私聊 |
| 打卡定时提醒 | `CLOCK_REMINDER_ENABLED=1`、`CLOCK_REMINDER_TIMES=08:55,18:30` | 默认开 |
| 禅道任务播报 | `ZENTAO_POLL_ENABLED=1`、`ZENTAO_POLL_SECONDS=300` | 默认开，间隔最小 60 秒 |

## 5. 禅道 bug → CodeBuddy 修复（进阶）

**机器人不会主动修复任何 bug**：轮询发现新 bug 只给你发通知，不调用 CodeBuddy；只有你明确发链接并确认后才修。

完整流程：私聊发 bug 链接或 `/修复#7746` → 机器人抓详情、回摘要并问「确认修复？」→ **你回复 `确认修复`** → CodeBuddy 在隔离工作区生成 diff 发回 →（若开了落盘）你再回 `确认落盘` → 应用到固定仓库当前工作区（**不提交、不推送**）。没有你的确认，机器人不会改动任何文件。

### 5.1 额外准备

1. **CodeBuddy CLI**：本机命令是 `buddycn`，随 CodeBuddy 客户端安装，确保在 PATH 里；首次先运行一次 `buddycn` 并按提示登录。CLI 使用你登录账号的模型，**不需要额外 API Key**。
2. **禅道账号**：需要有 bug 查看权限。
3. **固定仓库**：一个本地 git 仓库（例如下面示例中的前端项目），机器人只在它的隔离工作区里分析。

### 5.2 要填的配置

| 变量 | 示例 | 说明 |
|---|---|---|
| `ZENTAO_BASE_URL` | `https://zentao.dev.ctonetech.net` | 禅道地址，改成你自己的 |
| `ZENTAO_ACCOUNT` | `carter` | 禅道账号 |
| `ZENTAO_PASSWORD` | `xxx` | 禅道密码 |
| `ZENTAO_FIX_REPO` | `D:\workCode\AiWorkCode\ctmy_erp_vue.git` | 默认仓库绝对路径（省去每次填路径）；留空则确认修复时须带仓库路径 |
| `ZENTAO_FIX_APPLY` | `1` | 开启「确认后落盘」；留空只展示 diff，不改原仓库 |
| `CODING_AGENT` | 留空 | 留空 = 用 CodeBuddy CLI；要换 trae 才填 `trae` |
| `CODING_AGENT_BIN` | 留空 | `buddycn` 不在 PATH 时填它的绝对路径 |
| `HANDLE_TIMEOUT` | `900` | **必须大于 `CODING_AGENT_TIMEOUT`（默认 600）**，否则长任务会被看门狗掐断 |

> 可以先只填 `ZENTAO_ACCOUNT` / `ZENTAO_PASSWORD` 试跑：此时发链接回摘要 + 问「确认修复？」，你回复后才会调用 CodeBuddy，不确认就不会改任何仓库文件。

## 6. 启动

```bash
python -X utf8 -u -m app.runtime.reply_bot
```

Windows 后台运行（关掉终端也不停）：

```powershell
Start-Process python -ArgumentList '-X','utf8','-u','-m','app.runtime.reply_bot' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden
```

看到下面这些日志就说明起来了：

```
[BOOT] 群配置来源: ...（共 N 个群）
[BOOT] 管理员私聊入口已就绪 ...
[BOOT] 禅道任务播报已启用：轮询 300s
AI 自动回复机器人已启动
```

## 7. 验证

1. 群里 `@智能小助手 你好` → 收到回复。
2. 私聊自己发 `你好` → 收到回复（需配好管理员 ID）。
3. 打开 `health.json`：`pid` 有值、`heartbeat` 在刷新（30 秒内变化即正常）。
4. 禅道：私聊 `/修复#7746` → 收到摘要及「确认修复？」→ 回 `确认修复` → 收到 diff →（开了落盘时）回 `确认落盘` → 到前端仓库 `git status` 应看到改动。
   - 只回摘要、不回 `确认修复` 时，机器人不会调用 CodeBuddy，也不会改任何文件。

## 8. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动即退出：`请先在 .env 中填写 AGNES_API_KEY` | 没填 AGNES key | 填一个有效 key（视频链路与启动校验需要；生图走 SENSENOVA_API_KEY） |
| 文生图报「连接超时/没有返回」 | 未配 `SENSENOVA_API_KEY` 或网络异常 | 在 .env 填 SenseNova key；模型默认 `sensenova-u1.5-lite`，可用 `SENSENOVA_IMAGE_MODEL` 覆盖 |
| 启动即退出：`未找到 dws CLI` | 没装 / 没登录 DWS CLI | `npm install -g dingtalk-workspace-cli`，然后 `dws login` |
| 群里 @ 了没反应 | webhook token 错 / 关键词不匹配 / chat_id 不对 | 核对 `groups.json` 的 `access_token` 和 `keyword` |
| 私聊没反应 | 管理员 ID 没配 / 私聊入口未解析 | 检查 `ADMIN_OPEN_DINGTALK_IDS`，看启动日志是否有「管理员私聊入口已监听」 |
| `/修复#7746` 报「找不到编码智能体 CLI」 | `buddycn` 不在 PATH 或未登录 | 确认 `buddycn` 可执行且已登录，或填 `CODING_AGENT_BIN` |
| CLI 跑几分钟后无回复，日志出现「处理超时(240s)」 | `HANDLE_TIMEOUT` < `CODING_AGENT_TIMEOUT` | 把 `HANDLE_TIMEOUT` 设为 900 |
| 回 `确认落盘` 报 `git apply --check 失败` | 上次改动已落盘，上下文不匹配 | 先提交或撤销上次的改动，再修新 bug |
| 发 `/私聊某人说…` 回「没有发送私聊」 | 模型没真正调用发送工具却说了"成功"，被证据门禁拦下（防止骗你） | 按提示说清发给谁、发什么；真正发送前会让你确认 |
| 想关掉某个自动播报 | 环境变量开关 | `ZENTAO_POLL_ENABLED=0`、`APPROVAL_NOTIFY_ENABLED=0`、`CLOCK_REMINDER_ENABLED=0` |

## 9. 安全提醒

- `.env`、`groups.json`、`*.sqlite`、`health.json` 都已被 gitignore，**不要**用 `git add -f` 提交它们。
- 机器人**绝不主动修复 bug**：轮询只通知，必须你本人发链接并回 `确认修复` 才会调用 CodeBuddy。
- 禅道修复只在隔离工作区分析；确认落盘也只做 `git apply`，**不会 commit / push**。
- 涉及个人文件、日程、私聊、禅道的写操作默认只对管理员开放（`ADMIN_OPEN_DINGTALK_IDS`）。
