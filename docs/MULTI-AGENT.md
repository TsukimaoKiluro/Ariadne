# 多 agent 共用一个工作区

## 本机常驻（推荐，一条命令搞定）

```bash
ari serve start        # 后台起端点，只监听 127.0.0.1:8770
ari serve status       # 运行中 pid / 端口 / 工作区 / 自启 / 日志路径
ari serve install      # 写 ~/.ariadne/mcp.json，并合并进 Claude Desktop 配置
ari serve autostart on # 开机自启（HKCU\...\Run，不需要管理员）
ari serve stop         # 停掉
```

全部在本机：只绑 `127.0.0.1`，不开公网端口、不改防火墙。
日志在 `~/.ariadne/service.log`，状态在 `~/.ariadne/service.json`（stop/status 只认这个文件）。

账本是**一个工作区一份**的 SQLite 文件（`.ariadne/ledger.db`，WAL 模式）。
DSH 插件、Claude Code、Claude Desktop、ChatGPT 里的连接器、你在终端里敲的 `ari`——
连的都是同一个文件，所以不需要同步，也不会分裂成两套状态。

## 三种接入方式

| 客户端 | 接入方式 | 命令 / 配置 |
|---|---|---|
| 终端（主界面） | CLI | `python -m ari dash`（装过就是 `ari dash`） |
| DSH | 插件已内置 stdio MCP | 插件面板只是显示层，写操作走同一套工具 |
| Claude Code / Claude Desktop | stdio MCP | 见下方 `mcpServers` 配置 |
| ChatGPT 连接器 / 其他 HTTP 客户端 | HTTP MCP | `python -m ari mcp-http --port 8770`，端点 `http://127.0.0.1:8770/mcp` |

### 装成命令

```bash
pip install -e .      # pyproject.toml 里已声明 ari = ari.cli:yushang_main
ari where             # 这个目录用的是哪个账本
ari dash              # 一屏看板
```

### Claude Code / Desktop（stdio）

```json
{
  "mcpServers": {
    "ariadne": {
      "command": "python",
      "args": ["-m", "ari.mcp_server"],
      "cwd": "F:\\项目路径"
    }
  }
}
```

### ChatGPT 连接器 / 任意 HTTP 客户端

```bash
python -m ari mcp-http --port 8770            # 前台
curl http://127.0.0.1:8770/health             # 账本 + 租约 + 工具数
curl -X POST http://127.0.0.1:8770/mcp \
  -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"ari_working_set","arguments":{}}}'
```

ChatGPT 的自定义连接器要求 HTTPS 公网地址；本地跑通的话用 `cloudflared tunnel --url http://127.0.0.1:8770`
或 ngrok 拿一个 https 地址填进去即可。

## 并发不乱的三个机制

1. **WAL + busy_timeout**：读写不互斥，六个并发写实测全部成功（`tests/test_mcp_http.py`）。
2. **每线程一条连接**：HTTP 端 `ThreadingHTTPServer` 下不再共享 sqlite 连接（共享会直接抛
   `SQLite objects created in a thread can only be used in that same thread`）。
3. **文件租约**（`yushang_leases`）：写文件前先 `ari_lease`，被占就被拒并告诉你谁占着；
   写完 8 秒自动放手，60 秒 TTL 兜底，崩了也不会永久锁死。

## 一个工作区里怎么分工

- 每个 agent 用 `ari_claim` 认领一个**叶**节点；`active` 可以多条并存（绿色底），
  所以多个 agent 可以同时在树上不同枝工作。
- 动文件之前 `ari_lease(path, model)`；拿到才写。
- 做完 `ari_resolve_node(..., evidence=...)`，没证据不算 verified。
- 发现的衍生问题走 `ari_spawn_candidates`，进「待确认」等人裁决，不直接塞进工作集。

## 幂等与重试

HTTP 端点是无状态的：同一个请求重发不会写两遍（每个写操作都在自己的事务里），
但如果客户端不确定是否成功，先 `ari_working_set` / `ari_tree` 看一眼再决定，
不要盲目重发 `ari_add_node`（会多一个节点）。
