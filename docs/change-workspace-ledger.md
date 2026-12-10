# 变更：账本按工作区隔离

日期 2026-12-10 ／ 对应账本节点 n0015

## 1. 修改后的产物

- ari/core.py：新增 yushang_resolve_ledger / yushang_find_ledger_up / yushang_ledger_info / yushang_candidate_ledgers / yushang_looks_like_workspace；yushang_connect 签名改为 (db_path=None, workspace="")。
- ari/cli.py：新增 where 子命令与 --workspace 参数；init 输出改为解析结果。
- ari/mcp_server.py：13 个工具（新增 ari_where），每个工具都可带 workspace；每次响应首行标注 [ledger: 路径]；新增 per-db 连接缓存。
- 数据：data/ariadne.db → .ariadne/ledger.db（sqlite backup API，未用文件复制，避免 WAL 丢数据）。
- ~/.dsh/cordis.patch.yml：去掉 YUSHANG_ARI_DB 固定绑定。

## 2. 配置 diff

```diff
     - id: ariadne-mcp
       config:
         serverName: ariadne
         env:
-          YUSHANG_ARI_DB: F:\Ariadne-分枝管理\data\ariadne.db
           PYTHONIOENCODING: utf-8
```

行为 diff（同一个目录跑 ari where）：

```diff
- ledger:    F:\Ariadne-分枝管理\data\ariadne.db
- resolved:  cwd+walkup      （旧：固定 data/，与工作区无关）
+ ledger:    F:\Ariadne-分枝管理\.ariadne\ledger.db
+ resolved:  cwd+walkup      （新：按工作区解析，向上命中 .ariadne/）
```

## 3. 验证记录

| 步骤 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 迁移前节点数 | python -c 打印 data/ariadne.db count | 0 | 14 |
| 迁移（WAL 丢失的第一版） | Copy-Item data/ariadne.db .ariadne/ledger.db | 0 | 迁移后 0 — 证伪 |
| 迁移（sqlite backup） | src.backup(dst) | 0 | 迁移后 14，一致 |
| 解析 | python -m ari where | 0 | .ariadne/ledger.db, nodes 14 |
| 工作区语义 | python tests/test_workspace.py | 0 | ALL PASS（10 断言） |
| 语义回归 | python tests/test_e2e.py | 0 | ALL PASS |
| MCP 协议 | python tests/test_mcp.py | 0 | ALL PASS（13 工具） |
| 真进程解析 | cmd.exe /d /c python ari/mcp_server.py + ari_where | 0 | [ledger: .ariadne\ledger.db]，nodes 15 |
| 回滚验证 | $env:YUSHANG_ARI_DB=旧路径; ari where | 0 | data/ariadne.db, nodes 14 |

## 4. 回滚

```powershell
# 临时回滚（只影响本次进程）
$env:YUSHANG_ARI_DB='F:\Ariadne-分枝管理\data\ariadne.db'

# 永久回滚 MCP：在 ~/.dsh/cordis.patch.yml 的 ariadne-mcp 块 env 里加回
#   YUSHANG_ARI_DB: F:\Ariadne-分枝管理\data\ariadne.db

# 账本还原成老位置（幂等，反向复制）
python -c "import sqlite3;s=sqlite3.connect(r'.ariadne/ledger.db');d=sqlite3.connect(r'data/ariadne.db');s.backup(d);d.close();s.close()"
```
