import { DatabaseSync } from "node:sqlite";
import { createServer } from "node:http";
import { execFile, execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * Ariadne 面板的数据端：只读账本，按 dsh-plugin/client.js 的规则拼行。
 * 端口默认 8792，Vite dev server 用它做 /api 代理。
 */

const GLYPH = {
  proposed: "◇", open: "○", active: "●", blocked: "⊘",
  resolved: "◐", verified: "✓", archived: "·", merged: "⇥",
};
const STATUS_TONE = {
  active: "ok", verified: "ok", blocked: "err", proposed: "magenta",
  resolved: "warn", merged: "magenta", archived: "dim", open: "text",
};
const GIT_BADGE = {
  committed: ["✔", "ok"], modified: ["±", "warn"], untracked: ["+", "dim"],
  conflict: ["⚠", "err"], merged: ["→", "dim"],
};
const OBSOLETE = new Set(["archived", "merged"]);
const HEAT_TONES = new Set(["open", "proposed", "blocked"]);
const HEAT_GREEN = [78, 201, 122];
const HEAT_GRAY = [107, 116, 128];

// 每个接入的 agent 认领一个颜色：按名字排序取色，同一 agent 永远同色。
// ACTIVE 节点的 ● 和标题底色用它的 agent 的颜色，图例里列出 颜色↔agent。
const AGENT_PALETTE = [
  "#61afef", "#c678dd", "#e5c07b", "#4ec97a",
  "#e06c75", "#56b6c2", "#98c379", "#d19a66",
];
let agentColors = new Map();
let agentByNode = new Map();
let agentNames = [];

const agentOfNode = (id) => agentByNode.get(String(id)) || "";
const agentColor = (name) => agentColors.get(String(name)) || "#7d8590";

function hexToRgba(hex, alpha) {
  const value = String(hex).replace("#", "");
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const seg = (t, tone, style) => (style ? { t, tone, style } : { t, tone });

function heatColor(value) {
  const ratio = Math.max(0, Math.min(1, Number(value)));
  const rgb = HEAT_GREEN.map((channel, index) =>
    Math.round(channel + (HEAT_GRAY[index] - channel) * (1 - ratio)));
  return `rgb(${rgb.join(",")})`;
}

function heatOf(row) {
  const stamp = row.updated_at || row.created_at || "";
  const moment = Date.parse(String(stamp).replace(" ", "T"));
  if (Number.isNaN(moment)) return 0.5;
  const hours = Math.max(0, (Date.now() - moment) / 3.6e6);
  return Math.max(0, Math.min(1, 1 - hours / 48));
}

function nodeSegments(row, prefix = "") {
  const segments = [];
  const status = row.status || "open";
  const obsolete = OBSOLETE.has(status);
  const dimStyle = obsolete ? { color: "#5c6773" } : undefined;
  if (prefix) segments.push(seg(prefix, "dim", dimStyle));

  let tone;
  let style = dimStyle;
  if (HEAT_TONES.has(status)) {
    tone = "text";
    style = dimStyle || { color: heatColor(heatOf(row)) };
  } else {
    tone = obsolete ? "dim" : STATUS_TONE[status] || "text";
  }

  // ACTIVE：不按状态上色，按"是谁在干"上色，和顶部图例里的 agent 色一致
  const owner = status === "active" ? agentOfNode(row.id) : "";
  if (owner) {
    tone = "text";
    style = { color: agentColor(owner) };
  }

  segments.push(seg(GLYPH[status] || "?", tone, style));
  segments.push(seg(" " + row.id, obsolete ? "dim" : "id", dimStyle));
  if (row.source === "user") segments.push(seg(" ◆", "text", dimStyle || { color: "#c678dd" }));

  let titleStyle = obsolete ? { color: "#5c6773", textDecoration: "line-through" } : undefined;
  if (!obsolete && status === "active") {
    const tint = owner ? agentColor(owner) : "#4ec97a";
    titleStyle = { background: hexToRgba(tint, owner ? 0.26 : 0.34), borderRadius: "2px" };
  }
  segments.push(seg(" " + (row.title || ""), obsolete ? "dim" : "text", titleStyle));
  segments.push(seg("  " + (row.severity || ""), "dim", dimStyle));

  const badge = GIT_BADGE[row.git_state];
  if (badge) segments.push(seg(" " + badge[0], badge[1], dimStyle));
  return segments;
}

function forestOf(rows, showArchive = true) {
  const present = new Set(rows.map((row) => String(row.id)));
  const byParent = new Map();
  for (const row of rows) {
    let parent = row.parent_id || "";
    if (parent && !present.has(parent)) parent = "";
    if (!byParent.has(parent)) byParent.set(parent, []);
    byParent.get(parent).push(row);
  }
  const rank = { high: 0, med: 1, low: 2 };
  for (const bucket of byParent.values()) {
    bucket.sort((left, right) => {
      const delta = (rank[left.severity] ?? 3) - (rank[right.severity] ?? 3);
      return delta !== 0 ? delta : String(left.id).localeCompare(String(right.id));
    });
  }
  const visible = (row) => showArchive || (!OBSOLETE.has(row.status) && !row.parked);
  const forest = [];
  for (const root of byParent.get("") || []) {
    if (!visible(root)) continue;
    const branch = [];
    const walk = (items, prefix) => {
      const shown = items.filter(visible);
      shown.forEach((node, index) => {
        const last = index === shown.length - 1;
        branch.push({ node, prefix: prefix + (last ? "└─ " : "├─ ") });
        walk(byParent.get(String(node.id)) || [], prefix + (last ? "   " : "│  "));
      });
    };
    walk(byParent.get(String(root.id)) || [], "");
    forest.push({ root, rows: branch });
  }
  return forest;
}

function panelLines(dbPath, project) {
  const db = new DatabaseSync(dbPath, { readOnly: true });
  let rows = [];
  let leases = [];
  let activity = [];
  try {
    rows = db.prepare(
      "SELECT id, parent_id, status, title, severity, source, seq, created_at, updated_at " +
      "FROM yushang_nodes ORDER BY seq, id").all();
  } catch (err) { rows = []; }
  try {
    leases = db.prepare(
      "SELECT path, node_id, model, remaining, idle FROM yushang_leases ORDER BY id DESC LIMIT 8").all();
  } catch (err) { leases = []; }
  try {
    activity = db.prepare(
      "SELECT ts, node_id, action, actor, model FROM yushang_events ORDER BY seq DESC LIMIT 8").all();
  } catch (err) { activity = []; }
  db.close();

  const counts = {};
  for (const row of rows) counts[row.status] = (counts[row.status] || 0) + 1;
  const active = rows.filter((row) => row.status === "active");
  const following = rows.filter((row) => row.status === "open" || row.status === "proposed");
  const forest = forestOf(rows, true);

  // 谁在哪个节点上干活：优先取租约（node_id + model），其次取最近事件里的 model；
  // 账本里 model 常为空，就退回 actor（ai / human），保证每个接入方都有颜色。
  const agentKeyOf = (row) => String(row && (row.model || row.actor || "")).trim();
  agentByNode = new Map();
  for (const lease of leases) {
    const key = agentKeyOf(lease);
    if (lease.node_id && key) agentByNode.set(String(lease.node_id), key);
  }
  for (const event of [...activity].reverse()) {
    const key = agentKeyOf(event);
    if (event.node_id && key && !agentByNode.has(String(event.node_id))) {
      agentByNode.set(String(event.node_id), key);
    }
  }
  agentNames = [...new Set([
    ...leases.map(agentKeyOf),
    ...activity.map(agentKeyOf),
    ...agentByNode.values(),
  ].filter(Boolean))].sort();
  agentColors = new Map(agentNames.map((name, index) =>
    [name, AGENT_PALETTE[index % AGENT_PALETTE.length]]));

  const lines = [];

  lines.push({ segs: [seg("ACTIVE ", "dim"), seg(String(counts.active || 0), "ok"),
    seg("   NEXT ", "dim"), seg(String(following.length), "accent"),
    seg("   BLOCKED ", "dim"), seg(String(counts.blocked || 0), "err"),
    seg("   待确认 ", "dim"), seg(String(counts.proposed || 0), "magenta"),
    seg("   INBOX ", "dim"), seg("0", "warn")] });

  lines.push({ class: "ari-legend", segs: [
    seg("◆", "text", { color: "#c678dd" }), seg("用户提出 ", "text"),
    seg("○", "text", { color: "#4ec97a" }), seg("热度 ", "text"),
    seg("ACTIVE", "text", { background: "rgba(78, 201, 122, 0.34)", borderRadius: "2px", padding: "0 3px" }),
    seg(" 在做 ", "text"),
    seg("已归档", "text", { color: "#5c6773", textDecoration: "line-through" }),
    seg(" 灰字划线", "text")] });

  lines.push({ class: "ari-legend", segs: [
    seg("✔", "ok"), seg(" 已提交 ", "text"), seg("±", "warn"), seg(" ±HEAD ", "text"),
    seg("+", "dim"), seg(" 未入库 ", "text"), seg("⚠", "err"), seg(" ⚠冲突 ", "text"),
    seg("→", "dim"), seg(" →合并", "text")] });

  // agent 认领颜色：颜色 ↔ agent 的对照，ACTIVE 的 ● 与底色跟这里一致
  if (agentNames.length) {
    const segs = [seg("AGENT ", "dim")];
    agentNames.forEach((name, index) => {
      const color = agentColor(name);
      const count = [...agentByNode.values()].filter((value) => value === name).length;
      segs.push(seg("●", "text", { color }));
      segs.push(seg(` ${name}${count ? `×${count}` : ""}`, "dim", { color }));
      if (index < agentNames.length - 1) segs.push(seg("   ", "dim"));
    });
    lines.push({ class: "ari-legend", segs });
  }

  lines.push({ class: "ari-sec", segs: [seg("工作集", "accent")] });  if (active.length === 0) lines.push({ segs: [seg("没有 ACTIVE。用 work <id> 选一个。", "dim")] });
  for (const row of active) lines.push({ segs: nodeSegments(row) });
  if (following.length === 0) lines.push({ segs: [seg("没有待办。", "dim")] });
  following.forEach((row, index) => {
    lines.push({ segs: [seg(`  ${index + 1}. `, "dim"), ...nodeSegments(row)] });
  });

  lines.push({ class: "ari-sec", segs: [
    seg(`因果树 · ${forest.length} 根 · 含归档（标题划线）`, "accent")] });
  forest.forEach((branch, index) => {
    lines.push({ segs: [seg(`根 ${index + 1}  `, "dim"), ...nodeSegments(branch.root),
      seg(`  (${branch.rows.length} 项)`, "dim")] });
    for (const row of branch.rows) {
      lines.push({ segs: nodeSegments(row.node, "  " + row.prefix) });
    }
  });

  lines.push({ class: "ari-sec", segs: [
    seg(`资源调配 · ${leases.length} 个租约${leases.length ? "" : "（没有 AI 在占用文件）"}`, "accent")] });
  for (const lease of leases) {
    const hot = Number(lease.remaining || 0) <= 15;
    lines.push({ segs: [
      seg("  " + String(lease.path || "").slice(-44).padEnd(44, " "), "dim"),
      seg(" " + String(lease.model || "?").padEnd(20, " "), hot ? "warn" : "ok"),
      seg(` idle ${String(lease.idle ?? 0).padStart(2, " ")}s `, "dim"),
      seg(`剩 ${String(lease.remaining ?? 0).padStart(2, " ")}s`, hot ? "warn" : "dim")] });
  }

  if (activity.length) {
    lines.push({ class: "ari-sec", segs: [seg("最近事件", "accent")] });
    for (const event of activity) {
      lines.push({ segs: [
        seg(String(event.ts || "").slice(5, 16) + "  ", "dim"),
        seg(String(event.node_id || "-"), "id"),
        seg("  " + String(event.action || ""), "text"),
        seg("  " + String(event.actor || event.model || ""), "magenta")] });
    }
  }
  return lines;
}

function gitLine(workspace) {
  const run = (args) => {
    try {
      return execFileSync("git", args, { cwd: workspace, encoding: "utf8" }).trim();
    } catch (err) { return ""; }
  };
  const branch = run(["rev-parse", "--abbrev-ref", "HEAD"]);
  const head = run(["rev-parse", "--short", "HEAD"]);
  if (!branch || !head) return "git 不在仓库里";
  const dirty = run(["status", "--porcelain"]).split("\n").filter((line) => line.trim()).length;
  return `git ${branch} ${head} · 未提交 ${dirty}`;
}

const state = {
  workspace: process.env.ARI_WORKSPACE || resolve("."),
  project: process.env.ARI_PROJECT || "default",
};

function readBody(req) {
  return new Promise((done) => {
    let raw = "";
    req.on("data", (chunk) => { raw += chunk; });
    req.on("end", () => {
      try { done(raw ? JSON.parse(raw) : {}); } catch (err) { done({}); }
    });
  });
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url, "http://127.0.0.1");
  const send = (code, body, type = "application/json; charset=utf-8") => {
    res.writeHead(code, { "Content-Type": type, "Cache-Control": "no-store" });
    res.end(typeof body === "string" ? body : JSON.stringify(body));
  };

  if (url.pathname === "/health") return send(200, { ok: true, port: state.port });

  if (url.pathname === "/api/panel") {
    const dbPath = join(state.workspace, ".ariadne", "ledger.db");
    try {
      const lines = existsSync(dbPath) ? panelLines(dbPath, state.project) : [];
      return send(200, {
        workspace: state.workspace, project: state.project, db: dbPath,
        git: gitLine(state.workspace), at: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
        lines,
      });
    } catch (failure) {
      return send(500, { error: String(failure && failure.message || failure) });
    }
  }

  if (url.pathname === "/api/projects") {
    const rows = [];
    try {
      const registry = join(process.env.USERPROFILE || "", ".ariadne", "workspaces.json");
      if (existsSync(registry)) {
        const saved = JSON.parse(readFileSync(registry, "utf8"));
        for (const item of Array.isArray(saved) ? saved : saved.workspaces || []) {
          const path = typeof item === "string" ? item : item.path;
          if (path) rows.push({ workspace: path, project: "default", total: 0 });
        }
      }
    } catch (err) { /* 注册表拿不到不影响面板 */ }
    if (!rows.some((row) => row.workspace === state.workspace)) {
      rows.unshift({ workspace: state.workspace, project: state.project, total: 0 });
    }
    return send(200, { projects: rows });
  }

  if (url.pathname === "/api/open" && req.method === "POST") {
    const body = await readBody(req);
    if (body.workspace) state.workspace = body.workspace;
    if (body.project) state.project = body.project;
    return send(200, { ok: true, workspace: state.workspace, project: state.project });
  }

  if (url.pathname === "/api/command" && req.method === "POST") {
    const body = await readBody(req);
    const command = String(body.cmd || "").trim();
    if (!command) return send(200, { output: "" });
    if (command === "q" || command === "quit") return send(200, { output: "bye", exit: true });

    const translate = (line) => {
      const parts = line.split(/\s+/);
      const head = parts[0].toLowerCase();
      const rest = parts.slice(1);
      const map = { w: "work", c: "claim", l: "lease", u: "unlease", a: "add" };
      if (map[head]) return [map[head], ...rest];
      if (head === "x" || head === "resolve") {
        const out = ["resolve", rest[0] || "", "-r", "面板内 resolve"];
        if (rest.length > 1) out.push("-e", rest.slice(1).join(" "), "--verified");
        return out;
      }
      if (head === "p" || head === "prune") {
        return ["prune", rest[0] || "", "--action", rest[1] || "archive",
          "--reason", rest.slice(2).join(" ") || "面板剪枝"];
      }
      return parts;
    };

    const args = [...translate(command), "--workspace", state.workspace, "--project", state.project];
    execFile("ari", args, { cwd: state.workspace, timeout: 20000, encoding: "utf8" },
      (failure, stdout, stderr) => {
        if (failure && failure.code === "ENOENT") {
          return send(200, { output: "× 找不到 ari 命令（先 pip install -e .）" });
        }
        const text = `${stdout || ""}${stderr || ""}`.trim();
        send(200, { output: text || `（无输出，退出码 ${failure ? failure.code : 0}）` });
      });
    return;
  }

  send(404, { error: "not found" });
});

const wanted = Number(process.env.ARI_PORT || 8792);
state.port = wanted;

// 端口不写死：先按请求端口起，被占用就退回系统分配（0），启动行与 .port.json 都报真实端口
let printed = false;

function yushang_listen(port) {
  server.once("error", (failure) => {
    if (failure && failure.code === "EADDRINUSE" && port !== 0) {
      console.log(`[ari-panel] 端口 ${port} 已被占用，改用系统分配端口 …`);
      yushang_listen(0);
      return;
    }
    console.error("[ari-panel] listen failed: " + (failure && failure.message));
    process.exitCode = 1;
  });
  server.listen(port, "127.0.0.1", () => {
    if (printed) return;
    printed = true;
    const actual = server.address().port;
    state.port = actual;
    try {
      const here = dirname(fileURLToPath(import.meta.url));
      writeFileSync(join(here, "..", ".port.json"),
        JSON.stringify({ port: actual, workspace: state.workspace, pid: process.pid, at: new Date().toISOString() }, null, 2));
    } catch (err) { /* 写不进端口文件不影响服务 */ }
    console.log(`[ari-panel] http://127.0.0.1:${actual}  workspace=${state.workspace}`);
  });
}

yushang_listen(wanted);
