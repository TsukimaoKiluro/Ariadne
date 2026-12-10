using System.Diagnostics;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;

namespace Yushang.LeaseKeeper;

/// <summary>
/// 租约守护进程：账本（租约快照 JSON）是真相源，本进程只是执行器。
/// 对每个被租约覆盖的文件持有独占句柄（FileShare.None），别的进程再打开就是
/// "being used by another process"（sharing violation）——这是操作系统在拦，不是约定。
/// 租约消失 → CloseHandle，锁随之消失；本进程崩了，Windows 也会自动释放句柄。
/// </summary>
public static class Program
{
    private const int MaxFilesPerLease = 4000;
    private static readonly string[] SkipDirs = { ".git", "node_modules", "bin", "obj", "__pycache__", ".venv" };

    public static int Main(string[] args)
    {
        var options = YushangOptions.Parse(args);
        Console.OutputEncoding = Encoding.UTF8;
        using var keeper = new YushangKeeper(options);
        keeper.Run();
        return 0;
    }

    internal sealed class YushangOptions
    {
        public string Snapshot = YushangKeeper.DefaultSnapshot();
        public string Pipe = "yushang-leasekeeper";
        public int IntervalMs = 800;
        public bool NoPipe;
        public bool Verbose;

        public static YushangOptions Parse(string[] args)
        {
            var options = new YushangOptions();
            for (var index = 0; index < args.Length; index++)
            {
                switch (args[index])
                {
                    case "--snapshot" when index + 1 < args.Length:
                        options.Snapshot = args[++index];
                        break;
                    case "--pipe" when index + 1 < args.Length:
                        options.Pipe = args[++index];
                        break;
                    case "--interval" when index + 1 < args.Length:
                        options.IntervalMs = Math.Max(120, int.Parse(args[++index]));
                        break;
                    case "--no-pipe":
                        options.NoPipe = true;
                        break;
                    case "--verbose":
                        options.Verbose = true;
                        break;
                    case "--help":
                        Console.WriteLine("LeaseKeeper —— 按租约快照独占文件句柄（sharing violation 由内核执行）");
                        Console.WriteLine("  --snapshot <文件>   租约快照（默认 %TEMP%\\dsh-ariadne-leases.json）");
                        Console.WriteLine("  --pipe <名字>       命名管道名（默认 yushang-leasekeeper）");
                        Console.WriteLine("  --interval <毫秒>   轮询间隔（默认 800）");
                        Console.WriteLine("  --no-pipe           不提供管道接口");
                        Console.WriteLine("  --verbose           打印每个文件的加锁细节");
                        Environment.Exit(0);
                        break;
                }
            }
            return options;
        }
    }
}

internal sealed class YushangKeeper : IDisposable
{
    private readonly Program.YushangOptions _options;
    private readonly Dictionary<string, FileStream> _held = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, FileSystemWatcher> _watchers = new(StringComparer.OrdinalIgnoreCase);
    private readonly HashSet<string> _busy = new(StringComparer.OrdinalIgnoreCase);
    private readonly object _sync = new();
    private volatile bool _running = true;

    public YushangKeeper(Program.YushangOptions options) => _options = options;

    public static string DefaultSnapshot()
        => Path.Combine(Path.GetTempPath(), "dsh-ariadne-leases.json");

    public void Run()
    {
        Console.CancelKeyPress += (_, eventArgs) =>
        {
            eventArgs.Cancel = true;
            _running = false;
        };
        Console.WriteLine($"[keeper] snapshot={_options.Snapshot}");
        if (!_options.NoPipe)
        {
            var pipe = new Thread(YushangPipeLoop) { IsBackground = true, Name = "yushang-leasekeeper-pipe" };
            pipe.Start();
            Console.WriteLine($"[keeper] pipe=\\\\.\\pipe\\{_options.Pipe}");
        }

        while (_running)
        {
            try
            {
                Synchronize();
            }
            catch (Exception failure)
            {
                Console.WriteLine("[keeper] sync error: " + failure.Message);
            }
            Thread.Sleep(_options.IntervalMs);
        }
        ReleaseAll();
        Console.WriteLine("[keeper] stopped, all handles released");
    }

    private List<string> ReadWanted()
    {
        var wanted = new List<string>();
        try
        {
            if (!File.Exists(_options.Snapshot)) return wanted;
            using var document = JsonDocument.Parse(File.ReadAllText(_options.Snapshot));
            if (!document.RootElement.TryGetProperty("leases", out var leases)) return wanted;
            if (leases.ValueKind != JsonValueKind.Array) return wanted;
            foreach (var lease in leases.EnumerateArray())
            {
                if (!lease.TryGetProperty("path", out var pathNode)) continue;
                var path = pathNode.GetString();
                if (string.IsNullOrWhiteSpace(path)) continue;
                if (Directory.Exists(path)) ExpandDirectory(path, wanted);
                else if (File.Exists(path)) wanted.Add(Path.GetFullPath(path));
            }
        }
        catch (Exception failure)
        {
            Console.WriteLine("[keeper] snapshot unreadable: " + failure.Message);
        }
        return wanted;
    }

    private static void ExpandDirectory(string directory, List<string> target)
    {
        var stack = new Stack<string>();
        stack.Push(directory);
        var count = 0;
        while (stack.Count > 0 && count < 4000)
        {
            var current = stack.Pop();
            IEnumerable<string> files;
            IEnumerable<string> dirs;
            try
            {
                files = Directory.EnumerateFiles(current);
                dirs = Directory.EnumerateDirectories(current);
            }
            catch
            {
                continue;
            }
            foreach (var file in files)
            {
                target.Add(Path.GetFullPath(file));
                if (++count >= 4000) return;
            }
            foreach (var dir in dirs)
            {
                var name = Path.GetFileName(dir);
                if (Array.Exists(new[] { ".git", "node_modules", "bin", "obj", "__pycache__", ".venv" },
                        skip => string.Equals(skip, name, StringComparison.OrdinalIgnoreCase))) continue;
                stack.Push(dir);
            }
        }
    }

    private void Synchronize()
    {
        var wanted = new HashSet<string>(ReadWanted(), StringComparer.OrdinalIgnoreCase);
        lock (_sync)
        {
            // 释放不再需要的
            foreach (var path in _held.Keys.ToList())
            {
                if (wanted.Contains(path)) continue;
                try { _held[path].Dispose(); } catch { /* ignore */ }
                _held.Remove(path);
                Console.WriteLine("[keeper] release " + path);
            }
            // 补上新增的
            foreach (var path in wanted)
            {
                if (_held.ContainsKey(path)) continue;
                if (TryLock(path)) { }
            }
            // 目录租约的变化：给新文件补锁（存在毫秒级窗口，已知局限）
            EnsureWatchers(wanted);
        }
    }

    private bool TryLock(string path)
    {
        try
        {
            var stream = new FileStream(path, FileMode.Open, FileAccess.ReadWrite,
                FileShare.None, 1, FileOptions.None);
            _held[path] = stream;
            _busy.Remove(path);
            Console.WriteLine($"[keeper] lock   {path}");
            return true;
        }
        catch (IOException failure)
        {
            if (_busy.Add(path))
            {
                Console.WriteLine($"[keeper] busy   {path}  ({failure.Message.Split('\n')[0]})");
            }
            return false;
        }
        catch (UnauthorizedAccessException failure)
        {
            if (_busy.Add(path))
            {
                Console.WriteLine($"[keeper] denied {path}  ({failure.Message})");
            }
            return false;
        }
    }

    private void EnsureWatchers(HashSet<string> wanted)
    {
        foreach (var path in wanted)
        {
            var directory = Path.GetDirectoryName(path);
            if (string.IsNullOrEmpty(directory) || !Directory.Exists(directory)) continue;
            if (_watchers.ContainsKey(directory)) continue;
            try
            {
                var watcher = new FileSystemWatcher(directory)
                {
                    IncludeSubdirectories = false,
                    NotifyFilter = NotifyFilters.FileName | NotifyFilters.LastWrite | NotifyFilters.Size,
                    EnableRaisingEvents = true,
                };
                watcher.Created += (_, eventArgs) => TryLockIfWanted(eventArgs.FullPath);
                watcher.Changed += (_, eventArgs) => TryLockIfWanted(eventArgs.FullPath);
                watcher.Renamed += (_, eventArgs) => TryLockIfWanted(eventArgs.FullPath);
                _watchers[directory] = watcher;
            }
            catch
            {
                // 监视失败不影响已持有的锁
            }
        }
    }

    private void TryLockIfWanted(string path)
    {
        lock (_sync)
        {
            if (_held.ContainsKey(path)) return;
            if (!Directory.Exists(Path.GetDirectoryName(path))) return;
            if (File.Exists(path)) TryLock(path);
        }
    }

    private void ReleaseAll()
    {
        lock (_sync)
        {
            foreach (var stream in _held.Values) { try { stream.Dispose(); } catch { } }
            _held.Clear();
            foreach (var watcher in _watchers.Values) { try { watcher.Dispose(); } catch { } }
            _watchers.Clear();
        }
    }

    public void Dispose() => ReleaseAll();

    private void YushangPipeLoop()
    {
        while (_running)
        {
            try
            {
                using var server = new NamedPipeServerStream(_options.Pipe, PipeDirection.InOut, 4,
                    PipeTransmissionMode.Byte, PipeOptions.Asynchronous);
                server.WaitForConnection();
                using var reader = new StreamReader(server, Encoding.UTF8, false, 1024, true);
                using var writer = new StreamWriter(server, new UTF8Encoding(false)) { AutoFlush = true };
                var line = reader.ReadLine();
                writer.WriteLine(HandlePipeCommand(line ?? ""));
                server.Flush();
            }
            catch (Exception failure)
            {
                if (!_running) return;
                Console.WriteLine("[keeper] pipe error: " + failure.Message);
            }
        }
    }

    private string HandlePipeCommand(string command)
    {
        var parts = command.Trim().Split(' ', StringSplitOptions.RemoveEmptyEntries);
        var verb = parts.Length > 0 ? parts[0].ToLowerInvariant() : "status";
        lock (_sync)
        {
            switch (verb)
            {
                case "status":
                case "locks":
                    return JsonSerializer.Serialize(new
                    {
                        ok = true,
                        snapshot = _options.Snapshot,
                        held = _held.Keys.OrderBy(item => item).ToArray(),
                        busy = _busy.OrderBy(item => item).ToArray(),
                        pid = Environment.ProcessId,
                    });
                case "lock":
                    if (parts.Length < 2) return "{\"ok\":false,\"error\":\"lock <path>\"}";
                    var path = Path.GetFullPath(parts[1]);
                    if (!File.Exists(path)) return "{\"ok\":false,\"error\":\"no such file\"}";
                    return TryLock(path) ? "{\"ok\":true}" : "{\"ok\":false,\"error\":\"busy\"}";
                case "unlock":
                    if (parts.Length < 2) return "{\"ok\":false,\"error\":\"unlock <path>\"}";
                    var target = Path.GetFullPath(parts[1]);
                    if (!_held.TryGetValue(target, out var stream)) return "{\"ok\":false,\"error\":\"not held\"}";
                    stream.Dispose();
                    _held.Remove(target);
                    return "{\"ok\":true}";
                default:
                    return "{\"ok\":false,\"error\":\"unknown command\"}";
            }
        }
    }
}
