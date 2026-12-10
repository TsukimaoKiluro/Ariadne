using System.Diagnostics;
using Terminal.Gui;
using Attribute = Terminal.Gui.Attribute;

namespace Yushang.Ariadne.Panel;

/// <summary>一行面板内容：若干带前景/背景色的片段。</summary>
public sealed class YushangPanelLine
{
    public readonly List<(string Text, ConsoleColor Fg, ConsoleColor Bg)> Segs = new();

    public YushangPanelLine Add(string text, ConsoleColor fg,
        ConsoleColor bg = ConsoleColor.Black)
    {
        if (text.Length > 0) Segs.Add((text, fg, bg));
        return this;
    }

    public YushangPanelLine Chip(string text, ConsoleColor fg, ConsoleColor bg)
        => Add(" " + text + " ", fg, bg);
}

/// <summary>整页自绘视图：像 htop 那样把成品排版直接画在终端上，可滚动。</summary>
public sealed class YushangPanelView : View
{
    public readonly List<YushangPanelLine> Lines = new();
    private int _top;

    public YushangPanelView()
    {
        CanFocus = true;
        ColorScheme = YushangTheme.Base;
    }

    public void SetLines(List<YushangPanelLine> lines)
    {
        Lines.Clear();
        Lines.AddRange(lines);
        ClampTop();
        SetNeedsDisplay();
    }

    private int Page => Math.Max(1, Bounds.Height);

    private void ClampTop()
    {
        var max = Math.Max(0, Lines.Count - Page);
        if (_top > max) _top = max;
        if (_top < 0) _top = 0;
    }

    public override void Redraw(Rect bounds)
    {
        base.Redraw(bounds);
        ClampTop();
        var width = Bounds.Width;
        for (var row = 0; row < Bounds.Height; row++)
        {
            var index = _top + row;
            Move(0, row);
            if (index >= Lines.Count)
            {
                Driver.SetAttribute(YushangTheme.Base.Normal);
                Driver.AddStr(new string(' ', width));
                continue;
            }
            var used = 0;
            foreach (var (text, fg, bg) in Lines[index].Segs)
            {
                if (used >= width) break;
                var chunk = text.Length > width - used ? text[..(width - used)] : text;
                Driver.SetAttribute(Attribute.Make((Color)(int)fg, (Color)(int)bg));
                Driver.AddStr(chunk);
                used += chunk.Length;
            }
            if (used < width)
            {
                Driver.SetAttribute(YushangTheme.Base.Normal);
                Driver.AddStr(new string(' ', width - used));
            }
        }
    }

    public override bool ProcessKey(KeyEvent keyEvent)
    {
        switch (keyEvent.Key)
        {
            case Key.CursorUp:
                _top -= 1; ClampTop(); SetNeedsDisplay(); return true;
            case Key.CursorDown:
                _top += 1; ClampTop(); SetNeedsDisplay(); return true;
            case Key.PageUp:
                _top -= Page; ClampTop(); SetNeedsDisplay(); return true;
            case Key.PageDown:
                _top += Page; ClampTop(); SetNeedsDisplay(); return true;
            case Key.Home:
                _top = 0; SetNeedsDisplay(); return true;
            case Key.End:
                _top = Math.Max(0, Lines.Count - Page); SetNeedsDisplay(); return true;
            default:
                return base.ProcessKey(keyEvent);
        }
    }

    public override bool MouseEvent(MouseEvent mouseEvent)
    {
        if (mouseEvent.Flags.HasFlag(MouseFlags.WheeledUp))
        {
            _top -= 3; ClampTop(); SetNeedsDisplay(); return true;
        }
        if (mouseEvent.Flags.HasFlag(MouseFlags.WheeledDown))
        {
            _top += 3; ClampTop(); SetNeedsDisplay(); return true;
        }
        return base.MouseEvent(mouseEvent);
    }
}

/// <summary>把一页排版拼出来：抬头 → 计数彩色块 → 图例 → 工作集 → 因果树 → 租约 → 事件 → 尾注。</summary>
public static class YushangPanel
{
    private static readonly ConsoleColor DimFg = ConsoleColor.DarkGray;
    private static readonly ConsoleColor Fg = ConsoleColor.Gray;
    private static readonly ConsoleColor IdFg = ConsoleColor.Yellow;
    private static readonly ConsoleColor GreenFg = ConsoleColor.Green;

    public static List<YushangPanelLine> Build(YushangLedger ledger, string selectedId = "")
    {
        var nodes = ledger.Nodes();
        var lines = new List<YushangPanelLine>();

        // 抬头
        foreach (var line in YushangRender.Banner)
        {
            lines.Add(new YushangPanelLine().Add(line, ConsoleColor.Green));
        }
        lines.Add(new YushangPanelLine());

        // 头信息
        lines.Add(new YushangPanelLine().Add("问题账本 · ", DimFg).Add(ledger.Workspace, Fg));
        lines.Add(new YushangPanelLine().Add("ledger ", DimFg).Add(ledger.DbPath, Fg));
        lines.Add(new YushangPanelLine().Add("git ", DimFg)
            .Add(GitSummary(ledger.Workspace), GreenFg)
            .Add("   ·   ", DimFg).Add("ari · idle", DimFg));
        lines.Add(new YushangPanelLine());

        // 计数彩色块
        int Count(params string[] states) => nodes.Count(n => states.Contains(n.Status));
        var chips = new YushangPanelLine();
        chips.Chip($"ACTIVE {Count("active")}", ConsoleColor.Black, ConsoleColor.DarkGreen);
        chips.Add("  ", Fg);
        chips.Chip($"NEXT {Count("open", "proposed")}", ConsoleColor.Black, ConsoleColor.DarkYellow);
        chips.Add("  ", Fg);
        chips.Chip($"BLOCKED {Count("blocked")}", ConsoleColor.White, ConsoleColor.DarkRed);
        chips.Add("  ", Fg);
        chips.Chip($"待确认 {Count("proposed")}", ConsoleColor.Black, ConsoleColor.DarkMagenta);
        chips.Add("  ", Fg);
        chips.Chip("INBOX 0", ConsoleColor.Black, ConsoleColor.DarkCyan);
        lines.Add(chips);

        // 图例
        lines.Add(new YushangPanelLine()
            .Add("◆用户提出 ", ConsoleColor.Magenta)
            .Add("●ACTIVE ", ConsoleColor.Green)
            .Add("✓已验证 ", ConsoleColor.Green)
            .Add("◐已解决 ", ConsoleColor.Blue)
            .Add("⊘阻塞 ", ConsoleColor.Red)
            .Add("◇待确认 ", ConsoleColor.Magenta)
            .Add("·归档（灰+删除线感）", DimFg));
        lines.Add(new YushangPanelLine());

        // 工作集
        lines.Add(new YushangPanelLine().Add("工作集", Fg));
        var active = nodes.Where(n => n.Status == "active").ToList();
        if (active.Count == 0)
        {
            lines.Add(new YushangPanelLine().Add("  没有 ACTIVE。用 work <id> 选一个。", DimFg));
        }
        else
        {
            var index = 1;
            foreach (var node in active)
            {
                lines.Add(new YushangPanelLine()
                    .Add($"  {index}. ", DimFg)
                    .Add("● ", ConsoleColor.Green)
                    .Add(node.Id + " ", IdFg)
                    .Add(node.Title, Fg)
                    .Add("  " + node.Severity, DimFg));
                index++;
            }
        }
        lines.Add(new YushangPanelLine());

        // 因果树
        var roots = nodes.Where(n => string.IsNullOrEmpty(n.ParentId) && n.Status is not ("archived" or "merged"))
            .OrderBy(n => n.Id, StringComparer.Ordinal).ToList();
        lines.Add(new YushangPanelLine().Add($"因果树 · {roots.Count} 根", Fg));

        var children = nodes.Where(n => !string.IsNullOrEmpty(n.ParentId))
            .GroupBy(n => n.ParentId!)
            .ToDictionary(g => g.Key, g => g.ToList());

        var rootIndex = 1;
        foreach (var root in roots)
        {
            var kids = children.TryGetValue(root.Id, out var list) ? list : new List<YushangNode>();
            lines.Add(new YushangPanelLine()
                .Add($"根 {rootIndex}  ", DimFg)
                .Add(YushangRender.GlyphOf(root.Status) + " ", Tone(root.Status))
                .Add(root.Id + " ", IdFg)
                .Add(root.Title, Fg)
                .Add("  " + root.Severity, DimFg)
                .Add("  + · ", DimFg)
                .Add($"({kids.Count} 项)", DimFg));

            var shown = 0;
            foreach (var child in kids)
            {
                if (child.Status is "archived" or "merged") continue;
                if (shown++ >= 8) break;
                lines.Add(TreeRow(child, 1, children));
            }
            var hidden = kids.Count(k => k.Status is not ("archived" or "merged")) - Math.Min(8, shown);
            if (hidden > 0)
            {
                lines.Add(new YushangPanelLine().Add($"    …（{hidden} 项，按 p 展开）", DimFg));
            }
            rootIndex++;
        }
        lines.Add(new YushangPanelLine());

        // 资源调配
        var leases = ledger.Leases();
        lines.Add(new YushangPanelLine().Add("资源调配 · ", Fg)
            .Add(leases.Count == 0 ? "0 个租约（没有 AI 在占用文件）" : $"{leases.Count} 个租约", DimFg));
        foreach (var lease in leases.Take(6))
        {
            lines.Add(new YushangPanelLine()
                .Add("  " + lease.Path, Fg)
                .Add($"  {lease.Model}  {lease.RemainingSeconds}s", DimFg));
        }
        lines.Add(new YushangPanelLine());

        // 最近事件
        lines.Add(new YushangPanelLine().Add("最近事件", Fg));
        foreach (var item in ledger.Events(5))
        {
            var who = string.IsNullOrEmpty(item.Model) ? item.Actor : item.Model;
            lines.Add(new YushangPanelLine()
                .Add("  " + item.NodeId, IdFg)
                .Add("  " + item.Action, Fg)
                .Add("  " + who, ConsoleColor.Magenta)
                .Add("  " + item.Ts, DimFg));
        }
        lines.Add(new YushangPanelLine());

        // 尾注
        lines.Add(new YushangPanelLine()
            .Add("h 帮助 · w 开叶 · x 带证据 resolve · p 剪枝 · l 租约 · ↑↓ 滚动 · q 退出", DimFg));
        return lines;
    }

    private static YushangPanelLine TreeRow(YushangNode node, int depth,
        Dictionary<string, List<YushangNode>> children)
    {
        var indent = new string(' ', 4 + depth * 2);
        var line = new YushangPanelLine()
            .Add(indent, DimFg)
            .Add("└─ ", DimFg)
            .Add(YushangRender.GlyphOf(node.Status) + " ", Tone(node.Status))
            .Add(node.Id + " ", IdFg)
            .Add(node.Title, node.Status is "archived" or "merged" ? DimFg : Fg);
        if (node.Source == "user")
        {
            line.Add(" ◆", ConsoleColor.Magenta);
        }
        line.Add("  " + node.Severity, DimFg);
        if (children.TryGetValue(node.Id, out var kids) && kids.Count > 0)
        {
            line.Add($"  + · ({kids.Count} 项)", DimFg);
        }
        return line;
    }

    private static ConsoleColor Tone(string status) => status switch
    {
        "active" => ConsoleColor.Green,
        "verified" => ConsoleColor.Green,
        "blocked" => ConsoleColor.Red,
        "resolved" => ConsoleColor.Blue,
        "proposed" => ConsoleColor.Magenta,
        "archived" or "merged" => ConsoleColor.DarkGray,
        _ => ConsoleColor.Gray,
    };

    private static string GitSummary(string workspace)
    {
        try
        {
            var branch = Git(workspace, "rev-parse --abbrev-ref HEAD").Trim();
            var head = Git(workspace, "rev-parse --short HEAD").Trim();
            var dirty = Git(workspace, "status --porcelain").Split('\n',
                StringSplitOptions.RemoveEmptyEntries).Length;
            return $"{(branch.Length == 0 ? "?" : branch)} {head} · 未提交 {dirty}";
        }
        catch
        {
            return "（不是 git 仓库）";
        }
    }

    private static string Git(string workspace, string args)
    {
        var start = new ProcessStartInfo
        {
            FileName = "git",
            Arguments = args,
            WorkingDirectory = workspace,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        using var process = Process.Start(start);
        if (process is null) return "";
        var text = process.StandardOutput.ReadToEnd();
        process.WaitForExit(3000);
        return text;
    }
}
