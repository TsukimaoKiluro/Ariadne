"""Ariadne MCP server（stdio，newline-delimited JSON-RPC 2.0）。

一个工作区一个账本：每次工具调用都按 workspace 参数（缺省 = 进程 cwd）解析，
向上查找 .ariadne/ledger.db，找不到且不是工作区时退到 ~/.dsh/ariadne/。
每个响应首行带 [ledger: ...]，让模型随时看到自己在跟哪个账本说话。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ari import __version__
from ari import leases as leases_mod
from ari.core import (
    YUSHANG_TYPES,
    YushangAriError,
    yushang_accept,
    yushang_add_node,
    yushang_connect,
    yushang_find,
    yushang_ledger_info,
    yushang_claim,
    yushang_open_work,
    yushang_prune,
    yushang_render_show,
    yushang_render_tree,
    yushang_resolve,
    yushang_resolve_ledger,
    yushang_restore,
    yushang_who,
    yushang_spawn_candidates,
    yushang_stats,
    yushang_working_set,
)

YUSHANG_PROTOCOL = "2024-11-05"
YUSHANG_CONNS = {}


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}


YUSHANG_WORKSPACE_PROP = {
    "type": "string",
    "description": "工作区目录（绝对路径）。缺省按本进程 cwd 向上找账本；"
                   "当你正在改的目录不是当前账本所在工作区时，必须显式传它。",
}


YUSHANG_TOOLS = [
    {
        "name": "ari_working_set",
        "description": "开始任何一步之前先调这个。返回当前 active 节点、验收标准、不许变的行为、"
                       "可动的 NEXT、被阻塞项、待确认候选、以及 INBOX 计数。这就是本轮的上下文边界。",
        "inputSchema": _schema({
            "limit": {"type": "integer", "description": "NEXT 条数上限，默认 6"},
            "project": {"type": "string", "description": "项目分区，可空"},
        }),
    },
    {
        "name": "ari_where",
        "description": "确认当前工作区用的是哪个账本：返回账本路径、工作区、解析来源、节点数。"
                       "怀疑写到别的工作区时先调它。",
        "inputSchema": _schema({}),
    },
    {
        "name": "ari_open_work",
        "description": "【只许在叶上】把某个节点设为当前 active 工作项，并把其它 active 退回 open（排他）。返回任务书。节点若还有活的子节点就不是叶，本工具会直接拒绝：先确定它归属的根，用 ari_add_node 建一个可验收的叶，再对那个叶调用。"
                       "要并行（子代理同时开工）就用 ari_claim。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_claim",
        "description": "【只许在叶上】并入 active 但不降级其它 active——多个枝可以同时 active，给子代理并行用。节点若不是叶会被拒绝：先定根、建叶，再 claim 叶。"
                       "做完用 ari_release 放手。并发由调用方自己负责：同时改同一枝仍要串行。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_release",
        "description": "active -> open：并发协作里先做完的那条先放手，不影响其它 active。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_show",
        "description": "读一个节点的完整信息（验收、证据、边、历史）。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_add_node",
        "description": "新建节点。人类提出的需求才用；AI 自己发现的衍生问题一律用 ari_spawn_candidates。"
                       "例外（必须做）：当前工作点不在任何叶里时，先确定它归属的根，用本工具在根下切出一个"
                       "具体、可验收的叶，再 claim 那个叶——否则禁止开工。",
        "inputSchema": _schema({
            "title": {"type": "string"},
            "type": {"type": "string", "enum": list(YUSHANG_TYPES)},
            "parent_id": {"type": "string"},
            "detail": {"type": "string"},
            "acceptance": {"type": "string", "description": "什么算完成（可验证）"},
            "invariants": {"type": "string", "description": "哪些行为不能变"},
            "severity": {"type": "string", "enum": ["low", "med", "high"]},
            "project": {"type": "string"},
            "model": {"type": "string", "description": "产出这条记录的模型名，只用于溯源（面板不显示）"},
            "origin": {"type": "string", "enum": ["user", "ai", "scan"],
                       "description": "这条是怎么来的：user=用户提出的要求（面板里标紫色），ai=AI 发现，scan=bootstrap 扫描"},
        }, ["title"]),
    },
    {
        "name": "ari_spawn_candidates",
        "description": "把修复过程中发现的新问题登记为 proposed 候选（不直接挂进工作集）。"
                       "单次最多 5 条（硬上限 8）；重复标题会被合并并返回已有节点。",
        "inputSchema": _schema({
            "parent_id": {"type": "string", "description": "这些候选挂在哪个节点下"},
            "candidates": {"type": "array", "items": {"anyOf": [
                {"type": "string"},
                {"type": "object", "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "severity": {"type": "string", "enum": ["low", "med", "high"]},
                    "type": {"type": "string", "enum": list(YUSHANG_TYPES)},
                    "acceptance": {"type": "string"},
                }, "required": ["title"], "additionalProperties": False},
            ]}},
            "budget": {"type": "integer", "description": "本次预算，默认 5，硬上限 8"},
        }, ["parent_id", "candidates"]),
    },
    {
        "name": "ari_accept_candidate",
        "description": "人类确认候选后使用：proposed -> open。AI 不应该自己调这个。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_resolve_node",
        "description": "标记已解决。resolution 必填；verified=true 必须带 evidence（测试输出/commit/复现步骤）。",
        "inputSchema": _schema({
            "node_id": {"type": "string"},
            "resolution": {"type": "string"},
            "evidence": {"type": "string"},
            "verified": {"type": "boolean"},
        }, ["node_id", "resolution"]),
    },
    {
        "name": "ari_prune",
        "description": "剪枝：archive（归档，可恢复）、defer（休眠，保留状态）、merge（并入另一个节点）。"
                       "reason 必填；high 严重度需要 force=true。永不物理删除。",
        "inputSchema": _schema({
            "node_id": {"type": "string"},
            "action": {"type": "string", "enum": ["archive", "defer", "merge"]},
            "reason": {"type": "string"},
            "merged_into": {"type": "string"},
            "force": {"type": "boolean"},
        }, ["node_id", "action", "reason"]),
    },
    {
        "name": "ari_restore",
        "description": "撤销归档/休眠。",
        "inputSchema": _schema({"node_id": {"type": "string"}}, ["node_id"]),
    },
    {
        "name": "ari_tree",
        "description": "打印问题树（默认不含已归档）。",
        "inputSchema": _schema({
            "root_id": {"type": "string"},
            "max_depth": {"type": "integer"},
            "show_all": {"type": "boolean"},
            "project": {"type": "string"},
        }),
    },
    {
        "name": "ari_find",
        "description": "按标题/详情/验收搜索节点。",
        "inputSchema": _schema({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
    },
    {
        "name": "ari_link_file",
        "description": "把节点关联到一个文件。存 path + 内容 sha + git blob + 锚点文本："
                       "文件改了/改名了/删了，链接都不会丢，只会改 state（ok/modified/moved/missing）。",
        "inputSchema": _schema({
            "node_id": {"type": "string"},
            "path": {"type": "string", "description": "相对工作区的路径"},
            "root": {"type": "string", "description": "仓库根，缺省当前目录"},
        }, ["node_id", "path"]),
    },
    {
        "name": "ari_check_files",
        "description": "体检：重新解析所有文件关联（改名自动跟、删除标 missing 但保留链接）。",
        "inputSchema": _schema({"root": {"type": "string"}, "node_id": {"type": "string"}}),
    },
    {
        "name": "ari_lease",
        "description": "【写文件前必须先调】申请文件/目录租约。被别人占着会被拒绝，"
                       "错误信息里有持有者模型和还要等多久；60 秒没动静自动释放。",
        "inputSchema": _schema({
            "path": {"type": "string"},
            "model": {"type": "string", "description": "你的模型名"},
            "node_id": {"type": "string"},
            "ttl": {"type": "integer", "description": "租期秒数，默认 60"},
            "root": {"type": "string"},
        }, ["path"]),
    },
    {
        "name": "ari_leases",
        "description": "看当前所有租约：哪个文件被哪个模型占着、闲置多久、还剩几秒。",
        "inputSchema": _schema({}),
    },
    {
        "name": "ari_lease_release",
        "description": "放手：释放自己持有的文件/目录租约（别人的要 force）。写完就调一次，别人立刻能用，不必等 60 秒自动过期。",
        "inputSchema": _schema({
            "path": {"type": "string"},
            "model": {"type": "string"},
            "force": {"type": "boolean"},
            "root": {"type": "string"},
        }, ["path"]),
    },
    {
        "name": "ari_who",
        "description": "溯源：谁（哪个模型 / 人）什么时候动了哪条枝、做了什么。面板不显示，只按需查。",
        "inputSchema": _schema({
            "node_id": {"type": "string", "description": "只看这条枝；留空看全局"},
            "limit": {"type": "integer", "description": "最多几条，默认 20"},
        }),
    },
    {
        "name": "ari_stats",
        "description": "账本统计：状态分布、最大深度、AI 候选接受率、剪枝恢复率。",
        "inputSchema": _schema({}),
    },
]

for _tool in YUSHANG_TOOLS:
    _tool["inputSchema"]["properties"]["workspace"] = YUSHANG_WORKSPACE_PROP


def yushang_conn_for(workspace=""):
    """每个线程一条连接。

    以前是全进程共享一个 sqlite3 连接，单客户端 stdio 没问题；
    一旦走 HTTP 让多个 agent 同时连（ThreadingHTTPServer），
    sqlite3 的连接不是线程安全的，会直接抛 ProgrammingError。
    这里按 (线程, 账本路径) 缓存，既避免跨线程复用，也不每次重建。
    """
    info = yushang_resolve_ledger(workspace)
    key = (threading.get_ident(), str(info["db"]))
    conn = YUSHANG_CONNS.get(key)
    if conn is None:
        conn = yushang_connect(info["db"])
        YUSHANG_CONNS[key] = conn
    return conn, info


YUSHANG_WRITE_TOOLS = {
    "ari_open_work", "ari_claim", "ari_release", "ari_accept_candidate",
    "ari_resolve_node", "ari_prune", "ari_restore", "ari_add_node",
    "ari_spawn_candidates",
}
for _tool in YUSHANG_TOOLS:
    if _tool["name"] in YUSHANG_WRITE_TOOLS:
        _tool["inputSchema"].setdefault("properties", {})["model"] = {
            "type": "string",
            "description": "产出这条记录的模型名，只用于溯源（面板不显示）",
        }

def yushang_call(conn, name, args):
    # 溯源：调用方带 model 就记进事件表（不参与任何面板渲染）
    if isinstance(args, dict):
        model = args.get("model")
        if isinstance(model, str) and model.strip():
            os.environ["YUSHANG_ARI_MODEL"] = model.strip()
    if name == "ari_lease":
        try:
            return leases_mod.yushang_acquire(
                conn, args["path"], args.get("model") or "",
                args.get("node_id") or "", "",
                int(args.get("ttl") or leases_mod.YUSHANG_LEASE_TTL),
                args.get("root") or ".")
        except leases_mod.YushangLeaseError as failure:
            raise YushangAriError(str(failure))
    if name == "ari_leases":
        return leases_mod.yushang_render_leases(conn)
    if name == "ari_lease_release":
        return leases_mod.yushang_release(
            conn, args["path"], args.get("model") or "",
            args.get("force") is True, args.get("root") or ".")
    if name == "ari_link_file":
        return files_mod.yushang_link_file(
            conn, args["node_id"], args["path"],
            args.get("root") or ".", "ai")
    if name == "ari_check_files":
        return files_mod.yushang_check_files(
            conn, args.get("root") or ".", args.get("node_id") or "")
    if name == "ari_who":
        return yushang_who(conn, args.get("node_id") or "", int(args.get("limit") or 20))
    if name == "ari_working_set":
        return yushang_working_set(conn, int(args.get("limit") or 6), args.get("project") or "")
    if name == "ari_open_work":
        return yushang_open_work(conn, args["node_id"], actor="ai")
    if name == "ari_claim":
        return yushang_claim(conn, args["node_id"], actor="ai")
    if name == "ari_release":
        return yushang_release(conn, args["node_id"], actor="ai")
    if name == "ari_show":
        return yushang_render_show(conn, args["node_id"])
    if name == "ari_add_node":
        nid = yushang_add_node(
            conn,
            title=args["title"],
            type=args.get("type") or "issue",
            parent_id=args.get("parent_id") or "",
            detail=args.get("detail") or "",
            acceptance=args.get("acceptance") or "",
            invariants=args.get("invariants") or "",
            severity=args.get("severity") or "med",
            created_by="ai",
            source=args.get("origin") or "ai",
            status="open" if args.get("origin") == "user" else "",
            project=args.get("project") or "default",
        )
        return "added %s  %s" % (nid, args["title"])
    if name == "ari_spawn_candidates":
        return yushang_spawn_candidates(conn, args["parent_id"], args["candidates"],
                                        int(args.get("budget") or 0), actor="ai")
    if name == "ari_accept_candidate":
        return yushang_accept(conn, args["node_id"], actor="ai")
    if name == "ari_resolve_node":
        return yushang_resolve(conn, args["node_id"], args["resolution"],
                               args.get("evidence") or "", bool(args.get("verified")), actor="ai")
    if name == "ari_prune":
        return yushang_prune(conn, args["node_id"], args["action"], args["reason"],
                             args.get("merged_into") or "", bool(args.get("force")), actor="ai")
    if name == "ari_restore":
        return yushang_restore(conn, args["node_id"], actor="ai")
    if name == "ari_tree":
        return yushang_render_tree(conn, args.get("root_id") or "",
                                   int(args.get("max_depth") or 0),
                                   bool(args.get("show_all")),
                                   args.get("project") or "")
    if name == "ari_find":
        return yushang_find(conn, args["query"], int(args.get("limit") or 20))
    if name == "ari_stats":
        return yushang_stats(conn)
    raise YushangAriError("unknown tool: %s" % name)


def yushang_handle(msg):
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": params.get("protocolVersion") or YUSHANG_PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "ariadne", "version": __version__},
            "instructions": (
                "一个工作区一个账本。每轮先调 ari_working_set（必要时先 ari_where 确认账本）。"
                "只在叶里工作：节点若还有活的子节点就不是叶，禁止 work/claim；先确定它归属的根，用 ari_add_node 在根下新建可验收的叶，再 claim 那个叶。"
                "只动 ACTIVE 节点，只改 acceptance 覆盖的最小面，不动 invariants。"
                "完成后 ari_resolve_node（带 evidence 才算 verified）；"
                "发现的衍生问题走 ari_spawn_candidates，不要直接建 open 节点。"
            ),
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": YUSHANG_TOOLS}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}}
    if method == "tools/call":
        name = params.get("name") or ""
        args = dict(params.get("arguments") or {})
        workspace = args.pop("workspace", "") or ""
        try:
            conn, info = yushang_conn_for(workspace)
            if name == "ari_where":
                text = "ledger:    %s\nworkspace: %s\nresolved:  %s\nnodes:     %d" % (
                    info["db"], info["workspace"], info["source"],
                    conn.execute("SELECT COUNT(*) c FROM yushang_nodes").fetchone()["c"])
            else:
                text = yushang_call(conn, name, args)
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                "content": [{"type": "text", "text": "[ledger: %s]\n%s" % (info["db"], text)}],
                "isError": False}}
        except YushangAriError as exc:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": "ERR: %s" % exc}], "isError": True}}
        except Exception:
            tb = traceback.format_exc(limit=2).strip().splitlines()[-1]
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": "ERR: %s" % tb}], "isError": True}}
    return {"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def yushang_serve(db_path=None) -> int:
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if db_path:
        yushang_connect(db_path).close()
    info = yushang_ledger_info()
    sys.stderr.write("[ariadne] ready cwd=%s ledger=%s (%s)\n"
                     % (Path.cwd(), info["db"], info["source"]))
    sys.stderr.flush()
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                sys.stdout.write(json.dumps({
                    "jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}) + "\n")
                sys.stdout.flush()
                continue
            reply = yushang_handle(msg)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        for conn in YUSHANG_CONNS.values():
            try:
                conn.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(yushang_serve())
