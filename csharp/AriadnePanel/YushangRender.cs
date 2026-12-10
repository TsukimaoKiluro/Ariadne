using System.Text;

namespace Yushang.Ariadne.Panel;

/// <summary>把账本渲染成文本：抬头、计数条、树、租约、事件 —— 与 Python 面板同一套视觉语法。</summary>
public static class YushangRender
{
    public static readonly string[] Banner =
    {
        "█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀",
        "█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ",
        "▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀",
    };

    private static readonly Dictionary<string, string> Glyph = new()
    {
        ["proposed"] = "◇",
        ["open"] = "○",
        ["active"] = "●",
        ["blocked"] = "⊘",
        ["resolved"] = "◐",
        ["verified"] = "✓",
        ["archived"] = "·",
        ["merged"] = "→",
    };

    public static string GlyphOf(string status) => Glyph.TryGetValue(status, out var g) ? g : "?";

    public static string CountsLine(IReadOnlyList<YushangNode> nodes)
    {
        int Count(params string[] states) => nodes.Count(n => states.Contains(n.Status));
        var sb = new StringBuilder();
        sb.Append("ACTIVE ").Append(Count("active"));
        sb.Append("   NEXT ").Append(Count("open", "proposed"));
        sb.Append("   BLOCKED ").Append(Count("blocked"));
        sb.Append("   待确认 ").Append(Count("proposed"));
        sb.Append("   已解决 ").Append(Count("resolved"));
        sb.Append("   已验证 ").Append(Count("verified"));
        sb.Append("   已归档 ").Append(Count("archived", "merged"));
        return sb.ToString();
    }

    public static List<string> TreeLines(IReadOnlyList<YushangNode> nodes, bool showArchived = true)
    {
        var byParent = new Dictionary<string, List<YushangNode>>();
        foreach (var node in nodes)
        {
            var key = node.ParentId ?? "";
            if (!byParent.TryGetValue(key, out var bucket))
            {
                bucket = new List<YushangNode>();
                byParent[key] = bucket;
            }
            bucket.Add(node);
        }
        foreach (var bucket in byParent.Values)
        {
            bucket.Sort((a, b) =>
            {
                int Rank(string s) => s switch { "high" => 0, "med" => 1, "low" => 2, _ => 3 };
                var byRank = Rank(a.Severity).CompareTo(Rank(b.Severity));
                return byRank != 0 ? byRank : string.CompareOrdinal(a.Id, b.Id);
            });
        }

        var lines = new List<string>();
        void Walk(YushangNode node, string prefix)
        {
            var obsolete = node.Status is "archived" or "merged";
            if (obsolete && !showArchived)
            {
                foreach (var child in Children(byParent, node.Id))
                {
                    Walk(child, prefix);
                }
                return;
            }
            var marker = node.Source == "user" ? " ◆" : "";
            lines.Add($"{prefix}{GlyphOf(node.Status)} {node.Id} {node.Title}{marker}  {node.Severity}");
            var kids = Children(byParent, node.Id);
            for (var i = 0; i < kids.Count; i++)
            {
                Walk(kids[i], prefix + (i == kids.Count - 1 ? "└─ " : "├─ "));
            }
        }

        foreach (var root in byParent.TryGetValue("", out var top) ? top : new List<YushangNode>())
        {
            Walk(root, "");
        }
        return lines;
    }

    private static List<YushangNode> Children(Dictionary<string, List<YushangNode>> index, string id) =>
        index.TryGetValue(id, out var bucket) ? bucket : new List<YushangNode>();

    /// <summary>树的分段版本：每行带 (文本, 颜色) 片段，供自绘视图逐段上色。</summary>
    public static List<YushangTreeLine> TreeSegmentLines(IReadOnlyList<YushangNode> nodes,
        bool showArchived = true)
    {
        var byParent = new Dictionary<string, List<YushangNode>>();
        foreach (var node in nodes)
        {
            var key = node.ParentId ?? "";
            if (!byParent.TryGetValue(key, out var bucket))
            {
                bucket = new List<YushangNode>();
                byParent[key] = bucket;
            }
            bucket.Add(node);
        }
        foreach (var bucket in byParent.Values)
        {
            bucket.Sort((a, b) =>
            {
                int Rank(string s) => s switch { "high" => 0, "med" => 1, "low" => 2, _ => 3 };
                var byRank = Rank(a.Severity).CompareTo(Rank(b.Severity));
                return byRank != 0 ? byRank : string.CompareOrdinal(a.Id, b.Id);
            });
        }

        var lines = new List<YushangTreeLine>();
        void Walk(YushangNode node, string prefix)
        {
            var obsolete = node.Status is "archived" or "merged";
            if (obsolete && !showArchived)
            {
                foreach (var child in Children(byParent, node.Id)) Walk(child, prefix);
                return;
            }
            var line = new YushangTreeLine { Status = node.Status, NodeId = node.Id, Node = node };
            if (prefix.Length > 0) line.Segments.Add((prefix, YushangTheme.Dim));
            line.Segments.Add((GlyphOf(node.Status) + " ", YushangTheme.Tone(node.Status)));
            line.Segments.Add((node.Id + " ", obsolete ? YushangTheme.Dim : YushangTheme.Id));
            line.Segments.Add((node.Title, obsolete ? YushangTheme.Dim : YushangTheme.Title));
            if (node.Source == "user")
            {
                line.Segments.Add((" ◆", YushangTheme.Tone("proposed")));
            }
            line.Segments.Add(("  " + node.Severity, YushangTheme.Dim));
            lines.Add(line);

            var kids = Children(byParent, node.Id);
            for (var i = 0; i < kids.Count; i++)
            {
                Walk(kids[i], prefix + (i == kids.Count - 1 ? "└─ " : "├─ "));
            }
        }

        foreach (var root in byParent.TryGetValue("", out var top) ? top : new List<YushangNode>())
        {
            Walk(root, "");
        }
        return lines;
    }

    public static List<string> LeaseLines(IReadOnlyList<YushangLease> leases)
    {
        var lines = new List<string>();
        if (leases.Count == 0)
        {
            lines.Add("资源调配 · 0 个租约（没有 AI 在占用文件）");
            return lines;
        }
        lines.Add($"资源调配 · {leases.Count} 个租约");
        foreach (var lease in leases.Take(8))
        {
            lines.Add($"  {lease.Path}  {lease.Model}  {lease.RemainingSeconds}s");
        }
        return lines;
    }

    public static List<string> EventLines(IReadOnlyList<YushangEvent> events)
    {
        var lines = new List<string> { "最近事件" };
        foreach (var item in events)
        {
            var who = string.IsNullOrEmpty(item.Model) ? item.Actor : item.Model;
            lines.Add($"  {item.NodeId}  {item.Action}  {who}  {item.Ts}");
        }
        return lines;
    }

    public static string Detail(YushangNode node)
    {
        var sb = new StringBuilder();
        sb.AppendLine($"{GlyphOf(node.Status)} {node.Id}  {node.Title}");
        sb.AppendLine($"状态 {node.Status} · 类型 {node.Type} · 严重度 {node.Severity}"
                      + (node.Source == "user" ? " · ◆ 用户提出" : ""));
        sb.AppendLine($"创建 {node.CreatedAt} · 更新 {node.UpdatedAt}");
        if (node.ParentId is { Length: > 0 }) sb.AppendLine($"父节点 {node.ParentId}");
        sb.AppendLine();
        Section(sb, "详情", node.Detail);
        Section(sb, "验收", node.Acceptance);
        Section(sb, "不许变", node.Invariants);
        Section(sb, "证据", node.Evidence);
        Section(sb, "解决说明", node.Resolution);
        if (node.Status is "archived" or "merged")
        {
            Section(sb, "归档理由", node.ArchiveReason);
            Section(sb, "并入", node.MergedInto);
        }
        return sb.ToString();
    }

    private static void Section(StringBuilder sb, string title, string body)
    {
        if (string.IsNullOrWhiteSpace(body)) return;
        sb.AppendLine($"── {title} ──");
        sb.AppendLine(body.TrimEnd());
        sb.AppendLine();
    }

    /// <summary>一屏看板：抬头 + 计数 + 树 + 租约 + 事件 + 图例。</summary>
    public static string Dump(YushangLedger ledger)
    {
        var nodes = ledger.Nodes();
        var sb = new StringBuilder();
        foreach (var line in Banner) sb.AppendLine(line);
        sb.AppendLine($"工作区 {ledger.Workspace} · 项目 {ledger.Project} · 账本 {ledger.DbPath}");
        sb.AppendLine();
        sb.AppendLine(CountsLine(nodes));
        sb.AppendLine();
        foreach (var line in TreeLines(nodes)) sb.AppendLine(line);
        sb.AppendLine();
        foreach (var line in LeaseLines(ledger.Leases())) sb.AppendLine(line);
        sb.AppendLine();
        foreach (var line in EventLines(ledger.Events())) sb.AppendLine(line);
        sb.AppendLine();
        sb.AppendLine("○ 热度=越近越暖  ● ACTIVE  ✓ 已验证  · 归档  ◆ 用户提出");
        return sb.ToString();
    }
}
