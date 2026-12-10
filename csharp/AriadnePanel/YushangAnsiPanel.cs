using System.Diagnostics;
using System.Text;

namespace Yushang.Ariadne.Panel;

/// <summary>
/// 真彩手绘面板：不用 Terminal.Gui 画，直接往终端写 24 位色 ANSI。
/// 这样 #12301f 这种底色、#3fb950 这种绿都能跟 DSH 侧栏一模一样。
/// 进入/退出用备用屏幕缓冲（ESC[?1049h/l），退出后原终端内容原样还回来。
/// </summary>
public static class YushangAnsiPanel
{
    // DSH 面板那套色
    private const string Bg = "#0b0e14";
    private const string BgSoft = "#12161d";   // 状态条：只比底色亮一点点
    private const string Line = "#3f4650";     // 树线
    private const string Warm = "#c08a4a";     // 待确认 / 冲突：暖橙，不是紫
    private const string Fg = "#b3bcc7";
    private const string Dim = "#565e68";
    private const string Id = "#a08a4a";
    private const string Green = "#4e8f63";
    private const string BannerGreen = "#43785a";
    private const string Red = "#a3544f";
    private const string Blue = "#5c86b5";
    private const string Purple = "#9a74b8";
    private const string ChipActiveBg = "#13211a";
    private const string ChipNextBg = "#221d10";
    private const string ChipBlockBg = "#241615";
    private const string ChipPropBg = "#211a28";
    private const string ChipInboxBg = "#111e28";

    private sealed class Seg
    {
        public string Text = "";
        public string Fg = YushangAnsiPanel.Fg;
        public string? BgColor;
    }

    private sealed class Row
    {
        public readonly List<Seg> Segs = new();
        public Row Add(string text, string fg, string? bg = null)
        {
            if (text.Length > 0) Segs.Add(new Seg { Text = text, Fg = fg, BgColor = bg });
            return this;
        }
        public Row Chip(string text, string fg, string bg)
            => Add(" " + text + " ", fg, bg);
    }

    public static int Run(string db, string workspace, string project)
    {
        Console.OutputEncoding = Encoding.UTF8;
        var buffer = new StringBuilder();
        var typed = new StringBuilder();
        var input = new StringBuilder();
        var scroll = 0;
        var status = "h 帮助 · Enter 执行 · ↑↓ 滚动 · q 退出";

        try
        {
            Console.Write("\x1b[?1049h");   // 备用屏幕
            Console.Write("\x1b[?25l");     // 隐藏光标
            var stopwatch = Stopwatch.StartNew();
            var dirty = true;
            while (true)
            {
                if (dirty || stopwatch.ElapsedMilliseconds > 3000)
                {
                    stopwatch.Restart();
                    dirty = false;
                    Render(db, workspace, project, scroll, input.ToString(), status, buffer, out var maxScroll);
                    if (scroll > maxScroll) scroll = Math.Max(0, maxScroll);
                }

                if (!Console.KeyAvailable)
                {
                    Thread.Sleep(30);
                    continue;
                }

                var key = Console.ReadKey(true);
                // 不同终端把 q 送成 Key.Q 或只剩 KeyChar，两种都认；空输入时按 q 直接退出
                if (input.Length == 0 && (key.Key == ConsoleKey.Q || key.KeyChar == 'q' || key.KeyChar == 'Q'))
                {
                    break;
                }
                if (key.Key == ConsoleKey.C && key.Modifiers.HasFlag(ConsoleModifiers.Control))
                {
                    break;
                }
                switch (key.Key)
                {
                    case ConsoleKey.Escape:
                        input.Clear();
                        status = "h 帮助 · Enter 执行 · ↑↓ 滚动 · q 退出";
                        dirty = true;
                        continue;
                    case ConsoleKey.Enter:
                    {
                        var line = input.ToString().Trim();
                        input.Clear();
                        if (line.Length == 0) break;
                        if (line is "q" or "quit" or "exit") return 0;
                        if (line is "h" or "help")
                        {
                            status = "w 开叶 · c claim · x <id> 证据 · p <id> action 理由 · l/u 租约 · a 建节点 · s <id> 详情";
                            dirty = true;
                            break;
                        }
                        if (line.StartsWith("s "))
                        {
                            status = Detail(db, workspace, project, line[2..].Trim());
                            dirty = true;
                            break;
                        }
                        status = RunCli(workspace, project, line);
                        dirty = true;
                        break;
                    }
                    case ConsoleKey.Backspace:
                        if (input.Length > 0) input.Length--;
                        dirty = true;
                        break;
                    case ConsoleKey.UpArrow:
                        scroll = Math.Max(0, scroll - 1);
                        dirty = true;
                        break;
                    case ConsoleKey.DownArrow:
                        scroll += 1;
                        dirty = true;
                        break;
                    case ConsoleKey.PageUp:
                        scroll = Math.Max(0, scroll - Math.Max(1, Console.WindowHeight - 8));
                        dirty = true;
                        break;
                    case ConsoleKey.PageDown:
                        scroll += Math.Max(1, Console.WindowHeight - 8);
                        dirty = true;
                        break;
                    case ConsoleKey.F5:
                        dirty = true;
                        break;
                    default:
                        if (key.KeyChar >= 32 && key.KeyChar != 127)
                        {
                            input.Append(key.KeyChar);
                            dirty = true;
                        }
                        break;
                }
            }
            return 0;
        }
        finally
        {
            Console.Write("\x1b[?25h");     // 显示光标
            Console.Write("\x1b[?1049l");   // 退出备用屏幕，原终端内容回来
        }
    }

    private static void Render(string db, string workspace, string project, int scroll,
        string input, string status, StringBuilder buffer, out int maxScroll)
    {
        var rows = BuildRows(db, workspace, project, out var _);
        var width = Math.Max(60, Console.WindowWidth);
        var height = Math.Max(10, Console.WindowHeight);
        var bodyHeight = Math.Max(3, height - 4);
        maxScroll = Math.Max(0, rows.Count - bodyHeight);
        if (scroll > maxScroll) scroll = maxScroll;

        buffer.Clear();
        buffer.Append("\x1b[H");
        for (var row = 0; row < bodyHeight; row++)
        {
            var index = scroll + row;
            buffer.Append($"\x1b[{row + 1};1H");
            var used = 0;
            if (index < rows.Count)
            {
                foreach (var seg in rows[index].Segs)
                {
                    if (used >= width) break;
                    var text = seg.Text;
                    if (text.Length > width - used) text = text[..(width - used)];
                    buffer.Append($"\x1b[38;2;{Hex(seg.Fg)}m");
                    if (seg.BgColor is not null) buffer.Append($"\x1b[48;2;{Hex(seg.BgColor)}m");
                    buffer.Append(text);
                    if (seg.BgColor is not null) buffer.Append("\x1b[49m");
                    used += text.Length;
                }
            }
            buffer.Append("\x1b[38;2;").Append(Hex(Bg)).Append('m');
            if (used < width) buffer.Append(new string(' ', width - used));
            buffer.Append("\x1b[K");
        }

        // 输入行
        buffer.Append($"\x1b[{height - 1};1H\x1b[48;2;{Hex(BgSoft)}m\x1b[38;2;{Hex(Green)}m ari › \x1b[38;2;{Hex(Fg)}m{input}\x1b[K\x1b[49m");
        // 状态条：只比底色亮一点，字号不变，别用浅灰铺满
        buffer.Append($"\x1b[{height};1H\x1b[48;2;{Hex(BgSoft)}m\x1b[38;2;{Hex(Dim)}m {status}\x1b[K\x1b[49m");
        Console.Write(buffer.ToString());
        Console.Out.Flush();
    }

    private static List<Row> BuildRows(string db, string workspace, string project, out int maxScroll)
    {
        maxScroll = 0;
        var rows = new List<Row>();
        List<YushangNode> nodes;
        List<YushangLease> leases;
        List<YushangEvent> events;
        using (var ledger = new YushangLedger(db, workspace, project))
        {
            nodes = ledger.Nodes();
            leases = ledger.Leases();
            events = ledger.Events(5);
        }

        foreach (var line in YushangRender.Banner) rows.Add(new Row().Add(line, BannerGreen));
        rows.Add(new Row());
        rows.Add(new Row().Add("问题账本 · ", Dim).Add(workspace, Fg));
        rows.Add(new Row().Add("ledger ", Dim).Add(db, Fg));
        rows.Add(new Row().Add("git ", Dim).Add(Git(workspace, "rev-parse --abbrev-ref HEAD") + " "
            + Git(workspace, "rev-parse --short HEAD") + " · 未提交 "
            + Git(workspace, "status --porcelain").Split('\n', StringSplitOptions.RemoveEmptyEntries).Length, Green)
            .Add("   ·   ", Dim).Add("ari · idle", Dim));
        rows.Add(new Row());

        int Count(params string[] states) => nodes.Count(n => states.Contains(n.Status));
        rows.Add(new Row()
            .Add($"ACTIVE {Count("active")}", Green).Add("   ", Fg)
            .Add($"NEXT {Count("open", "proposed")}", Fg).Add("   ", Fg)
            .Add($"BLOCKED {Count("blocked")}", Red).Add("   ", Fg)
            .Add($"待确认 {Count("proposed")}", Warm).Add("   ", Fg)
            .Add("INBOX 0", Blue));
        rows.Add(new Row()
            .Add("◆", Purple).Add(" 用户提出   ", Dim)
            .Add("●", Green).Add(" ACTIVE   ", Dim)
            .Add("✓", Green).Add(" 已验证   ", Dim)
            .Add("◐", Blue).Add(" 已解决   ", Dim)
            .Add("⊘", Red).Add(" 阻塞   ", Dim)
            .Add("◇", Purple).Add(" 待确认   ", Dim)
            .Add("·", Dim).Add(" 归档", Dim));
        rows.Add(new Row()
            .Add("✓", Green).Add(" 已提交   ", Dim)
            .Add("+", Dim).Add(" HEAD   ", Dim)
            .Add("+", Dim).Add(" 未入库   ", Dim)
            .Add("⚠", Warm).Add(" 冲突   ", Dim)
            .Add("→", Dim).Add(" 合并", Dim));
        rows.Add(new Row());

        rows.Add(new Row().Add("工作集", Fg));
        var active = nodes.Where(n => n.Status == "active").ToList();
        if (active.Count == 0)
        {
            rows.Add(new Row().Add("  没有 ACTIVE。用 work <id> 选一个。", Dim));
        }
        else
        {
            var i = 1;
            foreach (var node in active)
            {
                rows.Add(new Row().Add($"  {i}. ", Dim).Add("● ", Green)
                    .Add(node.Id + " ", Id).Add(node.Title, Fg).Add("  " + node.Severity, Dim));
                i++;
            }
        }
        rows.Add(new Row());

        var children = nodes.Where(n => !string.IsNullOrEmpty(n.ParentId))
            .GroupBy(n => n.ParentId!).ToDictionary(g => g.Key, g => g.ToList());
        var roots = nodes.Where(n => string.IsNullOrEmpty(n.ParentId) && n.Status is not ("archived" or "merged"))
            .OrderBy(n => n.Id, StringComparer.Ordinal).ToList();
        rows.Add(new Row().Add($"因果树 · {roots.Count} 根 · 含归档（标题划线）", Fg));

        var rootIndex = 1;
        foreach (var root in roots)
        {
            var kids = children.TryGetValue(root.Id, out var list) ? list : new List<YushangNode>();
            rows.Add(new Row().Add($"根 {rootIndex} ", Line).Add(Glyph(root.Status) + " ", Tone(root.Status))
                .Add(root.Id + " ", Id).Add(root.Title, Fg).Add("  " + root.Severity, Line)
                .Add("  + · ", Line).Add($"({kids.Count} 项)", Dim));
            AddChildren(rows, root, children, 1, 6);
            rootIndex++;
        }
        var archivedRoots = nodes
            .Where(n => string.IsNullOrEmpty(n.ParentId) && n.Status is "archived" or "merged")
            .OrderBy(n => n.Id, StringComparer.Ordinal).ToList();
        foreach (var root in archivedRoots)
        {
            var kids = children.TryGetValue(root.Id, out var list) ? list : new List<YushangNode>();
            rows.Add(new Row().Add($"根 {rootIndex} ", Line)
                .Add(YushangRender.GlyphOf(root.Status) + " ", Dim)
                .Add(root.Id + " ", Dim).Add(root.Title, Dim)
                .Add("  " + root.Severity, Line)
                .Add("  + · ", Line).Add($"({kids.Count} 项，已归档)", Dim));
            foreach (var kid in kids.Take(4))
            {
                rows.Add(new Row().Add(new string(' ', 4) + "└─ ", Line)
                    .Add(YushangRender.GlyphOf(kid.Status) + " ", Dim)
                    .Add(kid.Id + " ", Dim).Add(kid.Title, Dim)
                    .Add("  " + kid.Severity, Line));
            }
            rootIndex++;
        }
        rows.Add(new Row());

        rows.Add(new Row().Add("资源调配 · ", Fg)
            .Add(leases.Count == 0 ? "0 个租约（没有 AI 在占用文件）" : $"{leases.Count} 个租约", Dim));
        foreach (var lease in leases.Take(6))
        {
            rows.Add(new Row().Add("  " + lease.Path, Fg)
                .Add($"  {lease.Model}  {lease.RemainingSeconds}s", Dim));
        }
        rows.Add(new Row());

        rows.Add(new Row().Add("最近事件", Fg));
        foreach (var item in events)
        {
            var who = string.IsNullOrEmpty(item.Model) ? item.Actor : item.Model;
            rows.Add(new Row().Add("  " + item.NodeId, Id).Add("  " + item.Action, Fg)
                .Add("  " + who, Purple).Add("  " + item.Ts, Dim));
        }
        return rows;
    }

    private static void AddChildren(List<Row> rows, YushangNode parent,
        Dictionary<string, List<YushangNode>> children, int depth, int remaining)
    {
        if (!children.TryGetValue(parent.Id, out var kids)) return;
        var shown = 0;
        foreach (var kid in kids)
        {
            if (kid.Status is "archived" or "merged") continue;
            if (shown++ >= remaining) break;
            var indent = new string(' ', 4 + depth * 2);
            var row = new Row().Add(indent, Line).Add("└─ ", Line)
                .Add(Glyph(kid.Status) + " ", Tone(kid.Status))
                .Add(kid.Id + " ", Id).Add(kid.Title, Fg);
            if (kid.Source == "user") row.Add(" ◆", Purple);
            row.Add("  " + kid.Severity, Line);
            var grandKids = children.TryGetValue(kid.Id, out var g) ? g.Count : 0;
            if (grandKids > 0) row.Add($"  ({grandKids} 项)", Dim);
            rows.Add(row);
            AddChildren(rows, kid, children, depth + 1, remaining - 1);
        }
        var hidden = kids.Count(k => k.Status is not ("archived" or "merged")) - Math.Min(remaining, shown);
        if (hidden > 0)
        {
            rows.Add(new Row().Add(new string(' ', 4 + depth * 2) + $"…（{hidden} 项）", Dim));
        }
    }

    private static string Glyph(string status) => status switch
    {
        "proposed" => "◇",
        "open" => "○",
        "active" => "●",
        "blocked" => "⊘",
        "resolved" => "◐",
        "verified" => "✓",
        "archived" => "·",
        "merged" => "→",
        _ => "?",
    };

    private static string Tone(string status) => status switch
    {
        "active" or "verified" => Green,
        "blocked" => Red,
        "resolved" => Blue,
        "proposed" => Purple,
        "archived" or "merged" => Dim,
        _ => Fg,
    };

    private static string Detail(string db, string workspace, string project, string nodeId)
    {
        try
        {
            using var ledger = new YushangLedger(db, workspace, project);
            var node = ledger.Nodes().FirstOrDefault(n => n.Id.Equals(nodeId, StringComparison.OrdinalIgnoreCase));
            if (node is null) return $"{nodeId} 不存在";
            var text = YushangRender.Detail(node).Replace("\r", " ").Replace("\n", " ");
            return text.Length > 300 ? text[..300] : text;
        }
        catch (Exception failure)
        {
            return "× " + failure.Message;
        }
    }

    private static string RunCli(string workspace, string project, string line)
    {
        try
        {
            var start = new ProcessStartInfo
            {
                FileName = "ari",
                WorkingDirectory = workspace,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                UseShellExecute = false,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            foreach (var part in Program.TranslateCommand(line))
            {
                start.ArgumentList.Add(part);
            }
            start.ArgumentList.Add("--workspace");
            start.ArgumentList.Add(workspace);
            start.ArgumentList.Add("--project");
            start.ArgumentList.Add(project);
            using var process = Process.Start(start);
            if (process is null) return "起不了 ari 进程";
            var stdout = process.StandardOutput.ReadToEnd();
            var stderr = process.StandardError.ReadToEnd();
            process.WaitForExit(20000);
            var text = (stdout + stderr).Trim().Replace("\r", " ").Replace("\n", " · ");
            return text.Length == 0 ? "（无输出，退出码 " + process.ExitCode + "）" : text;
        }
        catch (Exception failure)
        {
            return "× " + failure.Message;
        }
    }

    private static string Git(string workspace, string args)
    {
        try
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
            return process is null ? "" : process.StandardOutput.ReadToEnd().Trim();
        }
        catch
        {
            return "";
        }
    }

    private static string Hex(string color)
    {
        var value = color.TrimStart('#');
        var r = Convert.ToInt32(value[..2], 16);
        var g = Convert.ToInt32(value.Substring(2, 2), 16);
        var b = Convert.ToInt32(value.Substring(4, 2), 16);
        return $"{r};{g};{b}";
    }
}
