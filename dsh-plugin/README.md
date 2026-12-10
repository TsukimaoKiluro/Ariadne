# dsh-ariadne — Ariadne 问题账本插件

把 [Ariadne](F:/Ariadne-分枝管理) 的问题账本接进 DeepSeek​​ Harness。**一个工作区一个账本**，路径由引擎自己解析（`db > env > workspace > 向上找 .ariadne/ > 项目标记新建 > home 兜底`），界面形态对齐 dsh 自带的「文件 / 浏览器 / 终端」——右侧栏里的一个标签页。

## 两个半

- **Host 半**（`index.js` + `bridge/ariadne_bridge.py`）：按请求里的 `sessionId` 反查 `Session.header.cwd` 得到工作区，把这个工作区交给 `ari.core.yushang_resolve_ledger()`，账本位置和 `source` 原样回报——插件里没有第二套解析规则；一个工作区一个桥进程，不同工作区互不干扰。桥把账本读成结构化 JSON —— 节点、因果边、工作集分组、INBOX、统计、事件流；写入全走 `ari.core`，和 CLI、MCP 工具同一条代码路径。
- **网页半**（`client.js`）：在右侧栏注册一个标签类型（`sidebarRightTabs.register` + `sidebar.right.pane.tab`），由右侧栏决定停靠还是浮动。**纯命令驱动**：面板只读，没有一个按钮或可点的行，底部 `❯` 提示符接命令（`help` 有全表）；外观是终端风格，抬头一块 33×3 的 `▀▄█` 大字标。布局固定三块：抬头 / 看板（工作集 + 多根树 + 事件）/ 命令输出（最多占半屏，超出自己滚）+ 提示符；看板支持 `alt+↑↓←→` 二维平移，行不折行，深度与长标题靠横向滚动看。

## 命令

```
help                                     命令表
ls [all] · tree [all]                    回看板；all 含归档与 INBOX
show <id>                                节点详情（含 git 状态与热度）
work <id>                                设为当前 ACTIVE（排他：其它 active 降回 open）
claim <id> / release <id>                并入 / 释放 active——可多条并存（子代理并行）
accept <id>                              确认 proposed 候选
resolve <id> <说明>                       标记 resolved
verify <id> <说明与证据>                  标记 verified（证据必填）
prune <id> archive|defer|merge <理由> [--into <id>] [--force]
restore <id>                             撤销归档 / 休眠 / 合并
pull <id>                                INBOX 拉进工作集
add <标题>                                新建节点
git                                      git 三态汇总
refresh                                  重新读账本（clear / Ctrl+L 清屏）
alt+↑↓ · alt+←→                          上下 / 左右平移看板
```

## 并发：active 可以有多条

`work` 保持排他（"这一轮只做一件"的约定不变）；`claim` 显式并入 active 而不降级别人，`release` 只放自己。适用于派了子代理、几条枝同时开工的场景。树上 **绿底标题 = ACTIVE**，可以同时看到好几条；被本轮工具碰过的那条更亮一档（0.34 vs 0.18）；`○` 的字形颜色仍然表示热度衰减。

引擎侧对应 `yushang_claim` / `yushang_release`（[ari/core.py](ari/core.py)）、CLI `ari claim|release`、MCP 工具 `ari_claim` / `ari_release`（现在一共 15 个），事件流里记 `claim` / `release` 与 actor，并发由调用方自己负责——同时改同一枝仍要串行。

## 实时刷新与热度

- **工具一被调用就刷新**：Host 监听 `session/event` 里的 `tool/call`，凡是 `mcp__ariadne__ari_*`（或 `ari_*`）的调用，就把 `{tool, nodeId, turn}` 广播到 `GET /api/ariadne/events` 的 SSE 流；面板收到就重读一次账本。流断了自动退回 5s 轮询。自己写入（命令行 `act`）也会广播一次。
- **热度**：每个节点带 `heat ∈ [0,1]` 与 `working`。`turnDelta = 当前轮 - 最后一次被插件工具动过的轮次`，`heat = 1 - clamp(turnDelta / 5)`——本轮动过 = 1（绿 `rgb(78,201,122)`），≥5 轮前 = 0（灰 `rgb(107,116,128)`），中间线性过渡。`○ / ◇ / ⊘` 这些未完成状态的字形按热度上色；`working` 的节点标题铺一层绿底当"AI 正在这条枝上"。
- 轮次来自 `turn/start` 事件；节点 id 从工具参数里的 `node_id / parent_id / merged_into / id` 取。
- 标题下多一行 `ai ● n0015   turn 9`（或 `ai · idle`），`eventStreams` 计数写在就绪文件里，能看出面板有没有订上流。

## git 三态

每条枝（节点）带一个 git 标记，算出来而不是人工维护：取 `HEAD:<ledger>` 那份账本快照，与当前库逐节点比对 `status` 与 `updated_at`。

- `✓` **已提交**：节点在 HEAD 里且状态一致。
- `~` **提交后改过**：节点在 HEAD 里，但当前状态与提交时不同（改了没提交）。
- `·` **从未提交**：HEAD 里根本没有这个节点。

标题下方一行汇总 `git <branch>@<head> · committed N/M · ±dirty`；`git` 命令打印仓库根、HEAD、upstream、账本是否被跟踪、以及所有非 committed 的节点。账本文件没被 git 跟踪时，全部算 `·`，并在 `git` 输出里明说。计算带 2.5s 缓存，`git show` 读快照约几毫秒。

### 树上挂的 git 轨迹徽标

跟在节点标题后面；没有轨迹就不画。只有**异常**才给底色——最常见的「未纳入 git」用灰字，否则一屏几十个色块没法读：

| 徽标 | 样子 | 含义 |
| --- | --- | --- |
| `✔` | 绿底 | 节点当前状态与 HEAD 里的账本一致 |
| `±` | 橙底 | 与 HEAD 不一致（改了没提交） |
| `+` | 灰字、无底 | git 里从来没有这个节点 |
| `⚠` | 红底 | 账本处于合并冲突（porcelain 里的 `UU/AA/DU…`） |
| `→n0015` | 灰字 | 这条枝被合并进 n0015 |

计数条下面有一行图例（只在仓库存在时出现）：`✔ 已提交  ± 与 HEAD 不一致  + 未纳入 git  ⚠ 账本冲突  → 合并去向  ○ 热度：绿 = 本轮动过，灰 = ≥5 轮前`。抬头那行在有 upstream 时补 `→ origin/main ⇡前方提交数 ⇣落后提交数`，冲突时补 `⚠conflict`。

**刻意没采用的符号**：`✘`（git 里没有"失败"语义）、`●`/`○`（`○` 已经是 open 的状态字形，再用会撞义）、`－`（被删的节点不在账本里，树上没有它可标）、`⟳`（没有可判定的"同步中"）、`HEAD^`/`HEAD~N`（要逐节点回走历史才知道它在第几个提交，成本高收益低）、`A..B`/`A...B`/`@@`（diff 区间记法，树上没有可用位置）。

## 数据通道

Host 在 Connection 的 `/api` 通道上注册两个精确路由：

- `POST /api/ariadne/rpc`，体 `{ "op": "snapshot" | "node" | "activity" | "act" | "ping", "sessionId": "...", "args": {} }`
- `GET /api/ariadne/health`

`act` 支持 `open_work` / `accept` / `resolve` / `prune` / `restore` / `add_node` / `spawn_candidates` / `adopt_pull` / `init`，`actor` 固定 `human`（界面背后是人）。三条硬语义照旧：AI 只产出 `proposed`、`verified` 必须带 evidence、剪枝永不物理删除。

返回里带 `ledger: { db, workspace, source, exists }`——就是引擎的解析结果，界面顶部照抄显示，免得会话里悄悄写到别的工作区。

## 配置

在 profile 的 `cordis.patch.yml` 里覆盖 `ariadne` 行的 config：

```yaml
- id: ariadne
  config:
    ariSource: F:/Ariadne-分枝管理      # 引擎源码位置（import ari 用，唯一一处）
    fallbackWorkspace: F:/Ariadne-分枝管理   # 没有 session 时用哪个工作区
    dbOverride: ''                      # 非空则强制所有工作区共用一个账本（调试用）
    python: python                      # 解释器；要绝对路径就写绝对路径
    timeoutMs: 20000                    # 单次桥调用超时
```

`dbOverride` 为空时不会给子进程设 `YUSHANG_ARI_DB`（那会让所有工作区指到一个库），只传 `YUSHANG_ARI_WORKSPACE`。

## 就绪自检

插件激活时（以及每次 RPC 之后）写 `%TEMP%\dsh-ariadne-ready.json`：

```json
{
  "routes": true,
  "bridge": { "ok": true, "version": "0.2.0", "dbPath": "F:\\Ariadne-分枝管理\\data\\ariadne.db" },
  "selfTest": { "httpStatus": 200, "ok": true, "status": "ready", "nodes": 14, "next": 2 },
  "workspaces": { "F:\\Ariadne-分枝管理\\data\\ariadne.db": { "workspace": "F:\\Ariadne-分枝管理", "ledgerExists": true } },
  "liveBridges": ["f:\\ariadne-分枝管理\\data\\ariadne.db"]
}
```

`selfTest` 用同一个 RPC 处理函数跑一次 `snapshot`（不需要浏览器凭据）。`workspaces` 是见过的账本清单，`liveBridges` 是当前活着的桥——两条一起看就知道哪个工作区在用哪个库。

## 依赖与边界

- 需要 Python 3 与 Ariadne 引擎本体（`ari` 包，位置由 `ariSource` 指定）。桥不复制引擎代码。
- 模型侧的 12 个 `ari_*` 工具仍由 `ariadne-mcp` 行提供（本机在 `~/.dsh/cordis.patch.yml`）；插件只负责 Host 通道与界面，不重复注册同一批工具。**那一行必须带 `cwd`**（本机已设成 `F:\Ariadne-分枝管理`）：不给 cwd 时 MCP 进程在 profile 目录里解析账本，会和面板看的不是同一个库。
- 关掉插件：右侧栏标签与路由一起消失，各工作区的 `data/ariadne.db` 不动。

## 验证自己跑

```bash
python tests/bridge_smoke.py    # 23 项：读写链路 + 拒绝路径 + UTF-8 往返 + claim/release + workspace/ledger 回传
python tests/git_smoke.py       # 19 项：committed / modified / untracked 三态、upstream、冲突
node tests/heat_smoke.mjs       # 8 项：轮次差 → 热度梯度与 working 判定
python ../tests/test_multi_active.py   # 13 项：claim 并存 / work 排他 / release / 归档拒 claim
node --check index.js && node --check client.js
```
