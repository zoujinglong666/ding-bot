# 外部 MCP 服务接入（2026-12-16）

机器人通过单一只读工具 `mcp`（`server + tool + args`）调用外部 MCP 服务器。
实现：`app/tools/mcp_tools.py`；注册表入口在 `reply_bot.TOOL_REGISTRY["mcp"]`；
证据来源 `tool_evidence.TOOL_SOURCES["mcp"]`，失败前缀 `MCP 工具调用失败`
已登记 `tool_evidence._tool_failed`（失败不缓存、不当证据，I3/I4）。

## 设计约束（不可破坏）

- **只读白名单（I5/I6）**：每个 server 显式声明 `allow_tools`（支持 fnmatch
  通配，如 `maps_direction_*`），白名单外工具一律返回参数校验失败。
  写类 MCP 能力**不接入**；如确有写需求，必须走 `pending_action` 确认链，
  不允许悄悄加进白名单。
- **失败必告（I3/I4）**：所有连接/超时/调用异常统一 `MCP 工具调用失败` 前缀。
- **单一入口**：不把 MCP 工具逐个注册进 `TOOL_REGISTRY`；目录在拒绝信息里
  自描述（模型传错 server/tool 会收到可用清单）。

## 内置服务（未配置 MCP_SERVERS 时默认启用，免 key）

| server | 端点 | 能力 |
|---|---|---|
| `deepwiki` | `https://mcp.deepwiki.com/mcp` | GitHub 仓库问答（ask_wiki_question / read_wiki_structure / read_wiki_contents） |
| `context7` | `https://mcp.context7.com/mcp` | 最新库文档（resolve-library-id / get-library-docs） |

配置 `MCP_SERVERS` 后以配置为准（**整体替换**，不与内置合并）。

## 可选服务（需 key，写在 .env 的 MCP_SERVERS 里）

| server | 接入方式 | key 获取 |
|---|---|---|
| `amap` 高德地图 | 远程 `https://mcp.amap.com/mcp?key=<KEY>`（streamable HTTP） | [高德开放平台](https://lbs.amap.com) 控制台创建应用，Key 类型选「Web 服务」；天气/POI/路线/地理编码 |
| `tavily` 搜索 | 远程 `https://mcp.tavily.com/mcp/?tavilyApiKey=<KEY>` | [app.tavily.com](https://app.tavily.com)，免费每月 1000 credits；tavily_search / tavily_extract |
| `fetcher` 网页抓取 | 本地 stdio：`command:"npx", args:["-y","fetcher-mcp"]` | 免 key，需 Node.js ≥18；JS 渲染页面正文提取（公众号文章等） |
| GitLab 官方 MCP | 远程 `https://<实例URL>/api/v4/mcp`（GitLab ≥18.6，19.5 GA） | **暂缓**：需要 OAuth(mcp scope) 或 fine-grained PAT，legacy PAT 一律 403；待确认自建 GitLab 版本后接入 |

`.env.example` 里有完整 `MCP_SERVERS` JSON 示例；key 是敏感信息，
只写在本地 `.env`（已被 .gitignore 排除），不要提交。

## 新增一个 server

1. 在 `.env` 的 `MCP_SERVERS` 数组里加一项：`name` + `url`（远程）或
   `command/args`（本地 stdio）+ `allow_tools` 只读白名单。
2. 重启 `app.runtime.reply_bot`（`python -X utf8 -u -m app.runtime.reply_bot`），`load_servers()` 启动时读取。
3. 群里让模型先「用 mcp 查一下 xxx」，传错 tool 会返回可用工具清单。

## 已知边界

- 每次 `mcp` 调用都会新建 MCP 会话（HTTP 一次握手 / stdio 起一次子进程），
  延迟约 1–3s；调用频率上来后再做会话复用。
- 意图挂载：`web_search` / `knowledge` / `document_qa` / `general`
  四个意图允许使用 `mcp`（`app/agent_core/intent_layer.py` `INTENT_TOOLS`）。
- 测试契约见 `tests/test_mcp_tools.py`（注册守卫 / 白名单 / 失败前缀）。
