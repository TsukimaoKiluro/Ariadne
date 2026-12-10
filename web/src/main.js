import "./style.css";

const BANNER = [
  "█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀",
  "█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ",
  "▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀",
];

const board = document.getElementById("board");
const out = document.getElementById("out");
const cmd = document.getElementById("cmd");
const pick = document.getElementById("pick");
const banner = document.getElementById("banner");
banner.textContent = BANNER.join("\n");

const history = [];
let cursor = -1;

function paint(lines) {
  const frag = document.createDocumentFragment();
  for (const line of lines) {
    const segs = line.segs || [];
    const row = document.createElement("div");
    row.className = "ari-line" + (line.class ? " " + line.class : "");
    if (segs.length === 0) row.textContent = " ";
    for (const item of segs) {
      const text = Array.isArray(item) ? item[0] : item.t ?? "";
      const tone = Array.isArray(item) ? item[1] : item.tone || "text";
      const span = document.createElement("span");
      span.className = "t-" + tone;
      span.textContent = text;
      const style = Array.isArray(item) ? null : item.style;
      if (style) {
        if (style.color) span.style.color = style.color;
        if (style.background) span.style.background = style.background;
        if (style.borderRadius) span.style.borderRadius = style.borderRadius;
        if (style.padding) span.style.padding = style.padding;
        if (style.textDecoration) span.style.textDecoration = style.textDecoration;
      }
      row.appendChild(span);
    }
    frag.appendChild(row);
  }
  board.replaceChildren(frag);
}

async function refresh() {
  try {
    const res = await fetch("/api/panel", { cache: "no-store" });
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    paint(data.lines || []);
    document.getElementById("ws").textContent = data.workspace || "—";
    document.getElementById("db").textContent = data.db || "—";
    document.getElementById("git").textContent = data.git || "git —";
    if (data.project) document.getElementById("title").textContent = `问题账本 · ${data.project}`;
  } catch (err) {
    board.textContent = "× " + err.message;
  }
}

async function loadProjects() {
  try {
    const data = await (await fetch("/api/projects", { cache: "no-store" })).json();
    pick.replaceChildren();
    for (const row of data.projects || []) {
      const option = document.createElement("option");
      option.value = JSON.stringify(row);
      option.textContent = `${row.project} · ${row.workspace}`;
      pick.appendChild(option);
    }
  } catch (err) { /* 项目列表拿不到不影响主面板 */ }
}

pick.addEventListener("change", async () => {
  try {
    await fetch("/api/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(JSON.parse(pick.value)),
    });
    await refresh();
  } catch (err) { /* ignore */ }
});

cmd.addEventListener("keydown", async (event) => {
  if (event.key === "ArrowUp") {
    if (cursor < 0) cursor = history.length;
    if (cursor > 0) cursor -= 1;
    cmd.value = history[cursor] || "";
    event.preventDefault();
    return;
  }
  if (event.key === "ArrowDown") {
    if (cursor >= 0 && cursor < history.length - 1) { cursor += 1; cmd.value = history[cursor]; }
    else { cursor = history.length; cmd.value = ""; }
    event.preventDefault();
    return;
  }
  if (event.key !== "Enter") return;
  const text = cmd.value.trim();
  if (!text) return;
  cmd.value = "";
  history.push(text);
  cursor = history.length;
  try {
    const data = await (await fetch("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cmd: text }),
    })).json();
    out.textContent = "ari › " + text + "\n" + String(data.output || "").trim();
    if (data.exit) window.close();
  } catch (err) {
    out.textContent = "× " + err.message;
  }
  await refresh();
});

loadProjects();
refresh();
setInterval(refresh, 2000);
