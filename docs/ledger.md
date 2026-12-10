# Ariadne 问题账本

导出时间: 2026-12-10 13:16:49

## 树

```
○ n0001 [high] Ariadne v0.1 可用
├─ ✓ n0002 [high] MCP 注册进 DSH 并在会话里可用
├─ ✓ n0007 [high] 老项目接入：bootstrap 确定性扫描 + INBOX 车道
├─ ✓ n0015 [high] 账本按工作区隔离（.ariadne/ledger.db）
├─ ✓ n0003 [med] bootstrap 在真实仓库上的误报率
├─ ✓ n0005 [med] 一条命令回滚整批 adopted 导入
├─ ✓ n0006 [med] 决策：为什么不让 AI 从零建树
└─ ○ n0004 [low] 500 节点下 working_set 的响应时间
· n0008 [med] Adopted baseline 2026-12-10 · 4 项历史债务  parked
├─ · n0009 [low] area: (root)  parked
│  ├─ · n0010 [high] fixme README.md:71 /HACK、TODO、被 skip 的测试、被抑制的告警  parked
│  └─ · n0013 [low] suppress README.md:72 @ts-ignore  parked
└─ · n0011 [low] area: ari  parked
   ├─ · n0012 [high] fixme ari/bootstrap.py:42 |HACK|XXX)\b[:\s]*(.{0,110})"), "high"),  parked
   └─ · n0014 [low] suppress ari/bootstrap.py:45 @ts-ignore  parked
```

## 未关闭节点

| id | 状态 | 严重度 | 标题 | 验收 | 证据 |
| --- | --- | --- | --- | --- | --- |
| n0001 | open | high | Ariadne v0.1 可用 | CLI 与 MCP 都能被真实会话调用；剪枝可恢复；bootstrap 可整批回滚 |  |
| n0004 | open | low | 500 节点下 working_set 的响应时间 | ws < 150ms |  |
