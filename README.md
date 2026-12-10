# Ariadne — 问题账本 (issue ledger)

vibe coding 的真实瓶颈不是生成代码，是"修一个问题、产生三个、忘掉两个"。
Ariadne 把问题、因果、决策理由和验收外置成一张可查询的表，让 AI 和人围绕同一份状态工作。

它不是 issue tracker 的替代品。它只做三件 issue tracker 不做的事：
**因果边**（谁生出了谁）、**剪枝治理**（怎么合法地不做）、**工作集**（这一轮只给这么多）。

## 三条硬语义

1. **AI 不能自己往树上写。** ari_spawn_candidates 只产出 proposed 候选，人工 accept 才进工作集。
2. **resolved 不等于 verified。** 后者必须带 evidence（测试输出 / commit / 复现步骤）。
3. **剪枝永不物理删除。** archive / defer / merge 都只是一次状态变更 + 一条理由，随时 restore。

## 一个工作区一个账本

账本跟着工作区走，不跟工具走。目录里出现 .ariadne/ledger.db 就是一本账：

    <workspace>/.ariadne/ledger.db

解析顺序（先命中先用）：

1. --db 参数
2. YUSHANG_ARI_DB 环境变量
3. --workspace 参数 / YUSHANG_ARI_WORKSPACE
4. 从当前目录向上找 .ariadne/ledger.db（子目录天然复用父级那本）
5. 向上找老布局 data/ariadne.db（兼容）
6. 当前目录有 .git / package.json / pyproject.toml 等标记 → 在本目录新建
7. 都没有 → 退到 ~/.dsh/ariadne/ledger.db，并在 where 里标 fallback

随时可以问「我现在跟哪本账说话」：

    ari where

MCP 服务每次响应首行都带 [ledger: <路径>]，写错工作区一眼能看见；
真串台了就给那次调用加 workspace 参数。

## 安装

    cd <你的项目目录>
    python -m ari init

零依赖：只用 Python 标准库 (sqlite3)。

Windows 下加一个快捷入口：

    bin\ari.cmd ws

## 命令行

    ari ws                       # 工作集：当前 active + 可动 + 被阻塞 + 待确认
    ari add "标题" --accept "什么算完" --inv "哪些行为不能变" --sev high
    ari work n0007               # 把 n0007 设为当前唯一 active
    ari tree                     # 树视图（--all 含已归档）
    ari cand n0007 --title "衍生问题A" --title "衍生问题B"
    ari accept n0011             # 人类确认候选
    ari resolve n0007 -r "改了 X" -e "pytest: 31 passed" --verified
    ari prune n0012 --action archive --reason "本阶段不做" [--force]
    ari restore n0012
    ari stats                    # 剪枝恢复率 / AI 候选接受率
    ari export -o ledger.md

## 给 AI 的接口 (MCP)

stdio，newline-delimited JSON-RPC。注册到 DSH 的 cordis.patch.yml：

    - id: ariadne-mcp
      name: "@deepseek-ai/dsh-mcp-client"
      config:
        serverName: ariadne
        transport: stdio
        command: python
        args:
          - F:\Ariadne-分枝管理\ari\mcp_server.py
        env:
          YUSHANG_ARI_DB: F:\Ariadne-分枝管理\data\ariadne.db

暴露 12 个工具：ari_working_set / ari_open_work / ari_show / ari_add_node /
ari_spawn_candidates / ari_accept_candidate / ari_resolve_node / ari_prune /
ari_restore / ari_tree / ari_find / ari_stats。

## 老项目接入（这一步决定它会不会变成负担）

已有项目直接开新树会乱，原因不是节点多，是**历史债务会淹没当前工作集**。
所以 bootstrap 分成两条车道：

    ari bootstrap plan  --root . --limit 40    # 只看不写：会导入哪些条目
    ari bootstrap apply --root . --limit 40    # 导入 INBOX 车道
    ari adopt list                            # INBOX 里有什么
    ari adopt pull n0201                      # 只把真正要做的那条拉进工作集
    ari bootstrap reset --yes                 # 整批回滚（归档，不删行）

扫描是确定性的（不调模型）：FIXME/HACK、TODO、被 skip 的测试、被抑制的告警
（@ts-ignore / eslint-disable / # noqa / type: ignore）、被吞掉的 catch。
每条带 fingerprint，重复 apply 不产重复节点；整批回滚只归档不删除。

两条默认过滤（第一版实测的教训）：文档文件（.md/.rst/.txt）默认不扫，
扫描器自己的源码目录永远跳过——否则规则表里的 TODO 字面量会把自己扫成债务。
真要连文档一起扫：--with-docs，但预期误报率很高。

为什么不让 AI 从零建树：它会给你 200 个"建议重构"，你既不会做，也不敢删。
扫描给骨架，AI 只在做具体任务时补语义层，且补出来的只是候选。

## 叶规则（硬约束）

AI 只能在**叶**（没有活的子节点的节点）里干活。目标还有子节点时 `work` / `claim` 直接拒绝，并给出补救路径：
先确定它归属的根（一路上溯到没有父节点的节点），再用 `ari add` / `ari_add_node` 切出一个具体、可验收的叶，
然后 `claim` 那个叶。

```
只在叶里工作。n0001 有 2 个活的子节点（n0002 …），它是一根枝，不是一个可交付的点。
正确做法：先确定它归属的根，再用 ari_add_node 在根或它的枝下新建一个具体、可验收的叶，然后 claim 那个新叶。
```

判定在引擎里（`yushang_require_leaf`），CLI / MCP / 面板 / 桥四个入口同一套；`working_set` 的 NEXT 只列叶。
子节点全部归档后，父节点重新成为叶。

## 工作流契约（写进每次会话开头）

    ari ws  → 只做 ACTIVE 那一个 → 改 acceptance 覆盖的最小面 → 不动 invariants
    → ari resolve（带 evidence）→ 发现的新问题 ari cand，不直接挂树

## 验证

    python tests\test_e2e.py     # 26 项语义断言
    python tests\test_mcp.py     # 真起 MCP 进程收发 JSON-RPC

## 许可与署名

MIT（见 [LICENSE](LICENSE)）。**商业使用免费**，没有席位费、没有付费许可证。

分支、衍生版本、二次开发与商业再分发，只要求一件事：保留 [NOTICE](NOTICE) 里的署名——
注明来源仓库 <https://github.com/TsukimaoKiluro/Ariadne> 与许可协议 MIT，
改过源码就写「基于 Ariadne 修改」。详见 [COMMERCIAL.md](COMMERCIAL.md)。
