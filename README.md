# Ariadne — 问题账本 / Issue Ledger / 課題台帳

一个工作区一个账本。人提要求、AI 干活，两边共用同一棵问题树；谁在动哪个文件由租约约束。
One ledger per workspace. Humans file requests, agents do the work, both sides share one issue tree,
and file ownership is enforced by leases.
ワークスペースごとに 1 冊の台帳。人間が要求を出し、エージェントが作業し、同じ問題ツリーを共有します。
ファイルの所有はリースで強制されます。

---

## 中文

### 这是什么

- **问题树**：每个节点有 `acceptance`（什么算完成）和 `invariants`（哪些行为不许变），只在叶里工作。
- **三条硬语义**：① 只动 ACTIVE 节点；② 只改 acceptance 覆盖的最小面，不碰 invariants；③ 完成必须带 evidence 才算 verified。
- **一个工作区一个账本**：`<workspace>/.ariadne/ledger.db`（sqlite，WAL）。不同项目互不污染。
- **租约**：谁要改文件，先 `ari lease <path>`；写完 `ari unlease`。租约可以硬性执行（见下）。

### 引导式安装

```powershell
cd F:\Ariadne-分枝管理
.\install.ps1                 # 交互式：选语言 → 检查环境 → 装 CLI → 初始化账本 → 接 MCP → 可选装租约守护
.\install.ps1 -Lang en        # 指定语言（zh / ja / en）
.\install.ps1 -DryRun         # 只打印将要做什么，不改任何东西
.\install.ps1 -Yes            # 全默认、无人值守
```

安装脚本会做这些事，每一步都会把命令打出来：

1. 检查 `python`（≥3.9）、可选 `node` / `dotnet` / `git`
2. `python -m pip install -e . --no-build-isolation`（装出 `ari` 命令）
3. `ari init`（没有账本就建一个）或 `ari where`（已有就报告位置）
4. 问你要给哪个客户端接 MCP，并写好配置（见下）
5. 可选：把租约守护登记为登录自启（`schtasks`）

### 用起来

```powershell
ari                      # TUI：选工作区 → 进面板（q 退出）
ari app                  # 网页面板（本地 HTTP + 浏览器窗口）
ari add "<标题>"         # 提一个问题（用户提出的节点标紫 ◆）
ari work nA0009          # 设为 ACTIVE
ari resolve nA0009 -r "怎么解决的" -e "验证输出/命令" --verified
ari tree / ari show nA0009 / ari dash / ari stats
ari lease src/app.py --model my-agent    # 申请租约
ari leases                                # 谁占着什么、还剩多少秒
ari unlease src/app.py
ari mcp-http                              # HTTP MCP（默认 8770；被占用自动换端口，启动行打印真实地址）
python -m ari.mcp_server                  # stdio MCP（给单客户端）
```

### 让其他 agent 接入 MCP

两种接法，按客户端能力选：

**A. stdio（绝大多数客户端：Claude Desktop、Cursor、Cline、Continue）**

`ari` 的 stdio MCP 入口是 `python -m ari.mcp_server`，它在**当前目录**向上找 `.ariadne/ledger.db`。
所以先给目标工作区生成一个固定启动器（安装脚本会自动做，也可以手写）：

```bat
@echo off
cd /d F:\Ariadne-分枝管理
python -m ari.mcp_server
```

存成 `%USERPROFILE%\.ariadne\ari-mcp.cmd`，然后在客户端配置里指向它：

```json
{
  "mcpServers": {
    "ariadne": {
      "command": "C:\\Users\\<you>\\.ariadne\\ari-mcp.cmd",
      "args": []
    }
  }
}
```

配置文件位置：

| 客户端 | 路径 |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` |
| Cline / Continue | 扩展设置里的 MCP Servers（把上面的 JSON 粘进去） |
| DSH | 见下（DSH 用插件 + 桥，不走客户端配置） |

**B. HTTP（多个客户端同时接、或者客户端只支持 HTTP）**

```powershell
ari mcp-http                     # Streamable-HTTP，默认 127.0.0.1:8770
```

启动行会打印**真实**地址（端口被占用时自动改用系统分配端口）。客户端里填启动行给出的那个 URL；
也可以用脚本读回来，不必猜默认端口：

```powershell
(Get-Content "$env:USERPROFILE\.ariadne\endpoints.json" -Raw | ConvertFrom-Json).'mcp-http'.url
```

**C. DSH（DeepSeek Harness）**

```powershell
# 插件在 dsh-plugin/，用 link 方式挂进你的 profile
cd F:\Ariadne-分枝管理\dsh-plugin
npm install --no-fund --no-audit      # 如果需要
# 然后在 DSH profile 的 package.json 里加：
#   "dependencies": { "dsh-ariadne": "link:F:/Ariadne-分枝管理/dsh-plugin" }
# 并启用 bundle（include:ariadne / include:ariadne-mcp），重启 DSH。
```

挂上之后 DSH 会话里会多出 21 个 `ari_*` MCP 工具、侧栏面板、以及一个注入的提示词小节；
文件写入前会过租约闸（`ari lease` 会自动代你申请，被别的 agent 占着就拒）。

**验证接入成功**：在客户端里让它调用 `ari_working_set`（或 `ari_tree`），返回当前账本概况即成。

### 租约怎么变成硬规定

| 层 | 机制 | 谁在拦 |
|---|---|---|
| 工具层 | DSH 插件的 `tools.guard`：写/执行前必须持有覆盖目标的租约，没有就当场代申请 | 进程内，先拦 |
| 提交层 | `dsh-plugin/hooks/check_leases.py`（git pre-commit）：staged 文件必须在租约覆盖内 | git 提交时 |
| 系统层 | `tools/LeaseKeeper`：按租约对文件持独占句柄，别人的 open 直接 sharing violation | Windows 内核 |

```powershell
cd tools\LeaseKeeper
dotnet build -c Release
.\bin\Release\net9.0\LeaseKeeper.exe            # 常驻
```

### 许可

MIT，见 [LICENSE](LICENSE)；分支/商业使用需注明源仓库，见 [NOTICE](NOTICE)。

---

## 日本語

### これは何か

- **課題ツリー**：各ノードに `acceptance`（完了条件）と `invariants`（変えてはいけない振る舞い）があり、葉でのみ作業します。
- **3 つの硬い意味論**：① ACTIVE ノードだけを触る；② acceptance が覆う最小範囲だけを変える；③ 完了は evidence 付きでのみ verified。
- **1 ワークスペース 1 台帳**：`<workspace>/.ariadne/ledger.db`（sqlite / WAL）。
- **リース**：ファイルを変更する前に `ari lease <path>`、終わったら `ari unlease`。後述の方法で強制できます。

### ガイド付きインストール

```powershell
.\install.ps1              # 対話式：言語 → 環境確認 → CLI 導入 → 台帳初期化 → MCP 接続 → リース常駐（任意）
.\install.ps1 -Lang en     # 言語指定（zh / ja / en）
.\install.ps1 -DryRun      # 何をするか表示するだけ（変更なし）
.\install.ps1 -Yes         # 既定値で無人実行
```

スクリプトは各手順で実行するコマンドを表示します：`python`/`node`/`dotnet`/`git` の確認 →
`pip install -e .` → `ari init` または `ari where` → MCP クライアント設定の書き込み → 必要なら `schtasks` で常駐登録。

### 使い方

```powershell
ari                       # TUI（q で終了）
ari app                   # Web パネル
ari add "<課題>"          # 課題を追加
ari work nA0009           # ACTIVE にする
ari resolve nA0009 -r "解決内容" -e "検証ログ" --verified
ari lease src/app.py --model my-agent
ari leases
ari unlease src/app.py
ari mcp-http --port 8770  # HTTP MCP
python -m ari.mcp_server  # stdio MCP
```

### 他のエージェントを MCP で接続する

**stdio（Claude Desktop / Cursor / Cline など）**：`python -m ari.mcp_server` は**カレントディレクトリ**から
上に `.ariadne/ledger.db` を探します。まず固定ランチャーを作ります：

```bat
@echo off
cd /d F:\Ariadne-分枝管理
python -m ari.mcp_server
```

`%USERPROFILE%\.ariadne\ari-mcp.cmd` として保存し、クライアント設定に書きます：

```json
{
  "mcpServers": {
    "ariadne": { "command": "C:\\Users\\<you>\\.ariadne\\ari-mcp.cmd", "args": [] }
  }
}
```

| クライアント | 設定ファイル |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` |
| Cline / Continue | 拡張機能の MCP Servers 設定に上の JSON を貼る |

**HTTP（複数クライアント / HTTP のみ対応）**：`ari mcp-http` は起動時に**実際の URL** を表示します
（既定 8770、使用中なら OS 割り当てポートへ自動切替）。`~/.ariadne/endpoints.json` からも読めます。

**DSH**：`dsh-plugin/` を `link:F:/Ariadne-分枝管理/dsh-plugin` として profile に入れ、bundle を有効化して再起動。
`ari_*` ツール 21 個、サイドバーパネル、リースゲートが有効になります。

**接続確認**：クライアントから `ari_working_set` を呼び、台帳の概要が返れば成功です。

### リースの強制

| 層 | 仕組み | 誰が止めるか |
|---|---|---|
| ツール層 | DSH プラグインの `tools.guard`：書き込み/実行前にリース必須（無ければ自動取得） | プロセス内 |
| コミット層 | git pre-commit の `check_leases.py`：staged ファイルがリース範囲内か検査 | コミット時 |
| システム層 | `tools/LeaseKeeper`：排他ハンドルで保持し、他プロセスの open は sharing violation | Windows カーネル |

---

## English

### What it is

- **Issue tree**: every node carries `acceptance` (what counts as done) and `invariants` (what must not change). Work happens only in leaves.
- **Three hard semantics**: touch only ACTIVE nodes; change only the minimal surface acceptance covers; a completion is `verified` only with evidence.
- **One ledger per workspace**: `<workspace>/.ariadne/ledger.db` (sqlite, WAL).
- **Leases**: `ari lease <path>` before editing, `ari unlease` after. Can be enforced (see below).

### Guided install

```powershell
.\install.ps1              # interactive: language → environment → CLI → ledger → MCP → optional lease keeper
.\install.ps1 -Lang en     # pick language (zh / ja / en)
.\install.ps1 -DryRun      # print the plan, change nothing
.\install.ps1 -Yes         # unattended with defaults
```

The script prints every command it runs: check `python`/`node`/`dotnet`/`git` →
`pip install -e .` → `ari init` or `ari where` → write MCP client config → optional `schtasks` autostart.

### Usage

```powershell
ari                       # TUI (q to quit)
ari app                   # web panel
ari add "<title>"         # file an issue
ari work nA0009           # make it ACTIVE
ari resolve nA0009 -r "what you did" -e "verification output" --verified
ari lease src/app.py --model my-agent
ari leases
ari unlease src/app.py
ari mcp-http --port 8770  # HTTP MCP
python -m ari.mcp_server  # stdio MCP
```

### Wiring other agents over MCP

**stdio (Claude Desktop / Cursor / Cline / Continue)** — `python -m ari.mcp_server` walks up from the
**current directory** to find `.ariadne/ledger.db`, so give each workspace a fixed launcher:

```bat
@echo off
cd /d F:\Ariadne-分枝管理
python -m ari.mcp_server
```

Save as `%USERPROFILE%\.ariadne\ari-mcp.cmd`, then point the client at it:

```json
{
  "mcpServers": {
    "ariadne": { "command": "C:\\Users\\<you>\\.ariadne\\ari-mcp.cmd", "args": [] }
  }
}
```

| Client | Config file |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` |
| Cline / Continue | MCP Servers section in the extension settings — paste the JSON above |

**HTTP (several clients at once, or HTTP-only clients)**: `ari mcp-http` prints the real URL on startup
(default 8770, auto-switches to an OS-assigned port when busy). Read it back with
`(Get-Content "$env:USERPROFILE\.ariadne\endpoints.json" -Raw | ConvertFrom-Json).'mcp-http'.url` — never hardcode the port.

**DSH (DeepSeek Harness)**: add `"dsh-ariadne": "link:F:/Ariadne-分枝管理/dsh-plugin"` to your profile
dependencies, enable the bundle (`include:ariadne`, `include:ariadne-mcp`), restart DSH. You get the 21
`ari_*` tools, the sidebar panel, and the lease gate on file writes.

**Verify**: ask the client to call `ari_working_set`; a ledger summary means you are wired correctly.

### Making leases mandatory

| Layer | Mechanism | Who stops it |
|---|---|---|
| Tool | DSH plugin `tools.guard`: writes/commands need a lease covering the target (auto-acquired when free) | in-process |
| Commit | `dsh-plugin/hooks/check_leases.py` (git pre-commit): staged files must be covered | at commit |
| OS | `tools/LeaseKeeper`: exclusive handles, other processes get a sharing violation | Windows kernel |

```powershell
cd tools\LeaseKeeper
dotnet build -c Release
.\bin\Release\net9.0\LeaseKeeper.exe
```

### License

MIT — see [LICENSE](LICENSE). Forks and commercial use must credit the source repo — see [NOTICE](NOTICE).
