using System.Diagnostics;
using Terminal.Gui;

namespace Yushang.Ariadne.Panel;

/// <summary>
/// Ariadne 面板（C# / Terminal.Gui）。整屏接管当前终端：抬头 + 计数彩块 +
/// 图例 + 工作集 + 因果树 + 租约 + 事件 + 底部命令行，退出时用备用屏幕还原原终端。
/// 读账本走 Microsoft.Data.Sqlite（只读）；写命令翻成 ari 子命令交给 CLI。
/// </summary>
public static class Program
{
    private sealed class YushangOptions
    {
        public string Workspace = "";
        public string Project = "default";
        public string Db = "";
        public bool Dump;
        public bool Gui;
        public bool Help;
    }

    public static int Main(string[] args)
    {
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        var options = Parse(args);
        if (options.Help)
        {
            PrintHelp();
            return 0;
        }

        var workspace = ResolveWorkspace(options.Workspace);
        var db = ResolveDb(options.Db, workspace);
        if (db is null)
        {
            Console.WriteLine($"没找到账本：{workspace}\\.ariadne\\ledger.db");
            return 2;
        }

        if (options.Dump)
        {
            using var ledger = new YushangLedger(db, workspace, options.Project);
            Console.Write(YushangRender.Dump(ledger));
            return 0;
        }

        if (!options.Gui)
        {
            return YushangAnsiPanel.Run(db, workspace, options.Project);
        }

        try
        {
            return RunUi(db, workspace, options.Project);
        }
        catch (Exception failure)
        {
            Console.Error.WriteLine("界面起不来：" + failure.Message);
            Console.Error.WriteLine("（这个程序要占满当前终端，请在真实终端里直接运行，别在管道或重定向里跑。）");
            return 1;
        }
    }

    private static void PrintHelp()
    {
        Console.WriteLine("AriadnePanel —— 整屏面板（接管当前终端，q 退出还你原终端）");
        Console.WriteLine("  --workspace <目录>   工作区（默认当前目录，向上找 .ariadne/ledger.db）");
        Console.WriteLine("  --project <名字>     项目分区（默认 default）");
        Console.WriteLine("  --db <文件>          直接指定账本");
        Console.WriteLine("  --dump               只渲染一屏文本然后退出（无 TTY 自检用）");
        Console.WriteLine("  --gui                用 Terminal.Gui 渲染（默认是真彩手绘 ANSI）");
        Console.WriteLine("面板内命令：w <id> · c <id> · x <id> 证据 · p <id> archive 理由 · l <path> · u <path> · a <标题> · h 帮助 · q 退出");
    }

    private static YushangOptions Parse(string[] args)
    {
        var options = new YushangOptions();
        for (var i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--workspace" or "-w" when i + 1 < args.Length:
                    options.Workspace = args[++i];
                    break;
                case "--project" or "-p" when i + 1 < args.Length:
                    options.Project = args[++i];
                    break;
                case "--db" when i + 1 < args.Length:
                    options.Db = args[++i];
                    break;
                case "--dump" or "--once":
                    options.Dump = true;
                    break;
                case "--gui":
                    options.Gui = true;
                    break;
                case "--help" or "-h":
                    options.Help = true;
                    break;
                default:
                    if (options.Workspace.Length == 0 && !args[i].StartsWith('-'))
                    {
                        options.Workspace = args[i];
                    }
                    break;
            }
        }
        return options;
    }

    private static string ResolveWorkspace(string given)
    {
        var start = string.IsNullOrEmpty(given) ? Environment.CurrentDirectory : Path.GetFullPath(given);
        var dir = new DirectoryInfo(start);
        while (dir is not null)
        {
            if (File.Exists(Path.Combine(dir.FullName, ".ariadne", "ledger.db")))
            {
                return dir.FullName;
            }
            dir = dir.Parent;
        }
        return start;
    }

    private static string? ResolveDb(string given, string workspace)
    {
        if (!string.IsNullOrEmpty(given) && File.Exists(given)) return Path.GetFullPath(given);
        var local = Path.Combine(workspace, ".ariadne", "ledger.db");
        if (File.Exists(local)) return local;
        var home = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".dsh", "ariadne", "ledger.db");
        return File.Exists(home) ? home : null;
    }

    private static int RunUi(string db, string workspace, string project)
    {
        Application.Init();
        var top = Application.Top;
        top.ColorScheme = YushangTheme.Base;

        var win = new Window
        {
            X = 0,
            Y = 0,
            Width = Dim.Fill(),
            Height = Dim.Fill(),
            ColorScheme = YushangTheme.Base,
            Border = new Border { BorderStyle = BorderStyle.None },
        };
        top.Add(win);

        var panel = new YushangPanelView
        {
            X = 0,
            Y = 1,
            Width = Dim.Fill(),
            Height = Dim.Fill(4),
        };
        win.Add(panel);

        var rule = new Label(new string('─', 400))
        {
            X = 0,
            Y = Pos.AnchorEnd(3),
            Width = Dim.Fill(),
            Height = 1,
            ColorScheme = YushangTheme.Pane,
        };
        win.Add(rule);

        var prompt = new Label("ari ›")
        {
            X = 0,
            Y = Pos.AnchorEnd(2),
            Width = 6,
            ColorScheme = YushangTheme.Input,
        };
        win.Add(prompt);

        var entry = new YushangCommandField
        {
            X = 6,
            Y = Pos.AnchorEnd(2),
            Width = Dim.Fill(),
            ColorScheme = YushangTheme.Input,
        };
        win.Add(entry);

        var status = new Label("h 帮助 · Enter 执行 · ↑↓ 滚动 · F5 刷新 · q 退出")
        {
            X = 0,
            Y = Pos.AnchorEnd(1),
            Width = Dim.Fill(),
            ColorScheme = YushangTheme.Bar,
        };
        win.Add(status);

        void Reload()
        {
            try
            {
                using var ledger = new YushangLedger(db, workspace, project);
                panel.SetLines(YushangPanel.Build(ledger, workspace == "" ? "" : ""));
                var nodes = ledger.Nodes();
                status.Text = $"工作区 {workspace} · 项目 {project} · {nodes.Count} 条 · ↑↓ 滚动 · q 退出";
            }
            catch (Exception failure)
            {
                status.Text = "读账本失败：" + failure.Message;
            }
        }

        string RunCli(string line)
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
                    StandardOutputEncoding = System.Text.Encoding.UTF8,
                    StandardErrorEncoding = System.Text.Encoding.UTF8,
                };
                foreach (var part in TranslateCommand(line))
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
                var text = (stdout + stderr).Trim();
                return text.Length == 0 ? "（无输出，退出码 " + process.ExitCode + "）" : text;
            }
            catch (Exception failure)
            {
                return "× " + failure.Message;
            }
        }

        void Submit(string raw)
        {
            var line = (raw ?? "").Trim();
            entry.Text = "";
            if (line.Length == 0) return;
            if (line is "q" or "quit" or "exit")
            {
                Application.RequestStop();
                return;
            }
            if (line is "h" or "help")
            {
                status.Text = "w 开叶 · c claim · x <id> 证据 resolve · p <id> action 理由 · l/u 租约 · a 建节点 · q 退出";
                return;
            }
            var output = RunCli(line);
            status.Text = output.Replace("\r", " ").Replace("\n", " · ");
            Reload();
        }

        entry.Submitted = line => Submit(line);
        entry.KeyPress += keyArgs =>
        {
            if (keyArgs.KeyEvent.Key is Key.Enter || keyArgs.KeyEvent.Key == (Key.CtrlMask | Key.M))
            {
                keyArgs.Handled = true;
                Submit(entry.Text?.ToString() ?? "");
            }
        };

        // 窗口级按键：不管焦点在面板还是输入框，q / Esc 都能退出
        win.KeyPress += keyArgs =>
        {
            switch (keyArgs.KeyEvent.Key)
            {
                case Key.Q or Key.Esc when !entry.HasFocus:
                    Application.RequestStop();
                    keyArgs.Handled = true;
                    break;
                case Key.F5:
                    Reload();
                    keyArgs.Handled = true;
                    break;
            }
        };

        Reload();
        Application.MainLoop.AddTimeout(TimeSpan.FromSeconds(3), _ =>
        {
            Reload();
            return true;
        });

        Application.Run();
        Application.Shutdown();
        return 0;
    }

    /// <summary>面板短命令 → ari 真实子命令。</summary>
    internal static List<string> TranslateCommand(string line)
    {
        var parts = line.Split(' ', StringSplitOptions.RemoveEmptyEntries).ToList();
        if (parts.Count == 0) return parts;
        var head = parts[0].ToLowerInvariant();
        var rest = parts.Skip(1).ToList();
        switch (head)
        {
            case "w" or "work":
                return new List<string> { "work" }.Concat(rest).ToList();
            case "c" or "claim":
                return new List<string> { "claim" }.Concat(rest).ToList();
            case "x" or "resolve":
            {
                var args = new List<string> { "resolve" };
                if (rest.Count > 0) args.Add(rest[0]);
                args.Add("-r");
                args.Add("面板内 resolve");
                var evidence = string.Join(' ', rest.Skip(1));
                if (evidence.Length > 0)
                {
                    args.Add("-e");
                    args.Add(evidence);
                    args.Add("--verified");
                }
                return args;
            }
            case "p" or "prune":
            {
                var args = new List<string> { "prune" };
                if (rest.Count > 0) args.Add(rest[0]);
                var action = rest.Count > 1 ? rest[1] : "archive";
                var reason = rest.Count > 2 ? string.Join(' ', rest.Skip(2)) : "面板剪枝";
                args.Add("--action");
                args.Add(action);
                args.Add("--reason");
                args.Add(reason);
                return args;
            }
            case "l" or "lease":
                return new List<string> { "lease" }.Concat(rest).ToList();
            case "u" or "unlease":
                return new List<string> { "unlease" }.Concat(rest).ToList();
            case "a" or "add":
                return new List<string> { "add" }.Concat(rest).ToList();
            default:
                return parts;
        }
    }

    /// <summary>TextField 会把 Enter 吃掉，所以先截住再交 base。</summary>
    private sealed class YushangCommandField : TextField
    {
        public Action<string>? Submitted;

        public override bool ProcessKey(KeyEvent keyEvent)
        {
            if (keyEvent.Key is Key.Enter || keyEvent.Key == (Key.CtrlMask | Key.M))
            {
                Submitted?.Invoke(Text?.ToString() ?? "");
                return true;
            }
            return base.ProcessKey(keyEvent);
        }
    }
}
