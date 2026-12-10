# LeaseKeeper —— 租约守护进程

账本里的租约是「真相源」，这个进程只是**执行器**：对每个被租约覆盖的文件持有
独占句柄（`FileShare.None`），别的进程再打开就是 Windows 的 sharing violation——
**"The process cannot access the file ... because it is being used by another process."**
这不是约定，是内核在拦。

## 机制

```
%TEMP%\dsh-ariadne-leases.json      ← DSH 插件把账本租约落盘（真相源）
        │  每 800ms 轮询
        ▼
LeaseKeeper.exe
        │  FileStream(FileMode.Open, FileAccess.ReadWrite, FileShare.None)
        ▼
   被锁文件 ──── 其它进程 open → ERROR_SHARING_VIOLATION
```

租约消失 → `Dispose()` → 锁消失；守护进程自己崩了，Windows 也会回收句柄（不会留下永久锁死的文件）。

## 用法

```powershell
dotnet build -c Release
.\bin\Release\net9.0\LeaseKeeper.exe                 # 默认快照 + 默认管道名
.\bin\Release\net9.0\LeaseKeeper.exe --interval 400 --verbose
```

参数：

| 参数 | 含义 |
|---|---|
| `--snapshot <文件>` | 租约快照，默认 `%TEMP%\dsh-ariadne-leases.json` |
| `--pipe <名字>` | 命名管道名，默认 `yushang-leasekeeper` |
| `--interval <毫秒>` | 轮询间隔，默认 800 |
| `--no-pipe` | 不提供查询接口 |
| `--verbose` | 打印被占用/被拒的细节 |

## 管道接口

```powershell
$pipe = New-Object System.IO.Pipes.NamedPipeClientStream('.', 'yushang-leasekeeper', [System.IO.Pipes.PipeDirection]::InOut)
$pipe.Connect(2000)
$w = New-Object System.IO.StreamWriter($pipe, [System.Text.UTF8Encoding]::new($false)); $w.AutoFlush = $true
$r = New-Object System.IO.StreamReader($pipe)
$w.WriteLine('status'); $r.ReadLine(); $pipe.Dispose()
```

命令：`status` / `locks`（返回 held、busy、pid）、`lock <path>`、`unlock <path>`。

## 目录租约

租约路径是目录时，守护进程递归枚举其中的文件（跳过 `.git`、`node_modules`、`bin`、`obj`、
`__pycache__`、`.venv`，单条租约上限 4000 个文件）逐个加锁，并对目录挂
`FileSystemWatcher`，新建/改名/写入时立刻补锁。

## 已知局限（老实说）

1. **存在毫秒级窗口**：新文件从创建到被 `FileSystemWatcher` 补锁之间，别的进程有机会打开一次。
2. **挡不住"整份复制—改副本—覆盖回来"**：锁只保护被打开的那个 inode/文件，不追踪内容派生。
3. **只保护文件，不保护目录结构**（改名/删除目录不受影响）。
4. **管理员权限进程可以强行关闭句柄**（`Process Hacker` 之类），这不是防恶意的机制，是防"忘记申请租约"的机制。
5. 锁不跨重启：重启后靠快照重新加锁，重启那一刻窗口是开着的。

## 开机自启（可选）

```powershell
schtasks /Create /TN "YushangLeaseKeeper" /TR "F:\Ariadne-分枝管理\tools\LeaseKeeper\bin\Release\net9.0\LeaseKeeper.exe" /SC ONLOGON /RL LIMITED
```

## 和提交闸的关系

- `LeaseKeeper` = **事前**：物理上不让你写别人占着的文件。
- `dsh-plugin/hooks/check_leases.py`（git pre-commit）= **事后**：审计改动是否落在租约范围内。
- 两者共用同一份账本 `yushang_leases`，不会出现口径不一致。
