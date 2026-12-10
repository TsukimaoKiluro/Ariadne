using Microsoft.Data.Sqlite;

namespace Yushang.Ariadne.Panel;

/// <summary>一条账本节点（只读投影，字段与 yushang_nodes 对齐）。</summary>
public sealed class YushangNode
{
    public string Id = "";
    public long Seq;
    public string Type = "";
    public string Title = "";
    public string Status = "";
    public string Severity = "";
    public string? ParentId;
    public string Project = "";
    public string Acceptance = "";
    public string Evidence = "";
    public string Resolution = "";
    public string Source = "";
    public string CreatedAt = "";
    public string UpdatedAt = "";
    public string Detail = "";
    public string Invariants = "";
    public string ArchiveReason = "";
    public string MergedInto = "";
}

public sealed class YushangLease
{
    public string Path = "";
    public string Model = "";
    public double TouchedAt;
    public long Ttl;
    public int RemainingSeconds => Math.Max(0, (int)(TouchedAt + Ttl - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0));
}

public sealed class YushangEvent
{
    public string Ts = "";
    public string NodeId = "";
    public string Action = "";
    public string Model = "";
    public string Actor = "";
}

/// <summary>
/// 账本只读视图。C# 端自己读 sqlite，不经过 Python；写入类命令走 ari CLI（见 YushangRunner），
/// 这样叶闸、不可改名删除、seq 排序这些不变量仍然只有一份实现。
/// </summary>
public sealed class YushangLedger : IDisposable
{
    private readonly SqliteConnection _conn;

    public string DbPath { get; }
    public string Workspace { get; }
    public string Project { get; }

    public YushangLedger(string dbPath, string workspace, string project)
    {
        DbPath = dbPath;
        Workspace = workspace;
        Project = project;
        var builder = new SqliteConnectionStringBuilder
        {
            DataSource = dbPath,
            Mode = SqliteOpenMode.ReadOnly,
            Cache = SqliteCacheMode.Shared,
            Pooling = false,
        };
        _conn = new SqliteConnection(builder.ToString());
        _conn.Open();
    }

    public List<YushangNode> Nodes()
    {
        var list = new List<YushangNode>();
        using var cmd = _conn.CreateCommand();
        cmd.CommandText =
            "SELECT id, seq, type, title, status, severity, parent_id, project, acceptance, " +
            "evidence, resolution, source, created_at, updated_at, detail, invariants, " +
            "archive_reason, merged_into FROM yushang_nodes " +
            "WHERE project = $project ORDER BY seq, id";
        cmd.Parameters.AddWithValue("$project", Project);
        using var reader = cmd.ExecuteReader();
        while (reader.Read())
        {
            list.Add(new YushangNode
            {
                Id = reader.GetString(0),
                Seq = reader.GetInt64(1),
                Type = reader.GetString(2),
                Title = reader.GetString(3),
                Status = reader.GetString(4),
                Severity = reader.GetString(5),
                ParentId = reader.IsDBNull(6) ? null : reader.GetString(6),
                Project = reader.GetString(7),
                Acceptance = reader.GetString(8),
                Evidence = reader.GetString(9),
                Resolution = reader.GetString(10),
                Source = reader.GetString(11),
                CreatedAt = reader.GetString(12),
                UpdatedAt = reader.GetString(13),
                Detail = reader.GetString(14),
                Invariants = reader.GetString(15),
                ArchiveReason = reader.GetString(16),
                MergedInto = reader.GetString(17),
            });
        }
        return list;
    }

    public List<YushangLease> Leases()
    {
        var list = new List<YushangLease>();
        using var cmd = _conn.CreateCommand();
        cmd.CommandText = "SELECT path, model, touched_at, ttl FROM yushang_leases ORDER BY touched_at DESC";
        using var reader = cmd.ExecuteReader();
        while (reader.Read())
        {
            list.Add(new YushangLease
            {
                Path = reader.GetString(0),
                Model = reader.GetString(1),
                TouchedAt = reader.GetDouble(2),
                Ttl = reader.GetInt64(3),
            });
        }
        return list;
    }

    public List<YushangEvent> Events(int limit = 8)
    {
        var list = new List<YushangEvent>();
        using var cmd = _conn.CreateCommand();
        cmd.CommandText =
            "SELECT ts, node_id, action, model, actor FROM yushang_events ORDER BY seq DESC LIMIT $limit";
        cmd.Parameters.AddWithValue("$limit", limit);
        using var reader = cmd.ExecuteReader();
        while (reader.Read())
        {
            list.Add(new YushangEvent
            {
                Ts = reader.GetString(0),
                NodeId = reader.IsDBNull(1) ? "" : reader.GetString(1),
                Action = reader.GetString(2),
                Model = reader.GetString(3),
                Actor = reader.GetString(4),
            });
        }
        return list;
    }

    public void Dispose() => _conn.Dispose();
}
