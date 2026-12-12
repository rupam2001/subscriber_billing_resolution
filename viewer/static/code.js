/* Code tab: a small read-only, VS Code-like browser (Monaco editor from a CDN, file tree, tabs, highlighted lines). */
"use strict";

const MONACO = "https://cdn.jsdelivr.net/npm/monaco-editor@0.52.0/min/vs";
const IDE = { tree: null, files: {}, open: [], active: null, editor: null, deco: null, expanded: new Set(), ready: null, filter: "" };
const ICON = { py: ["Py", "#3b82f6"], md: ["M↓", "#60a5fa"], sql: ["DB", "#f59e0b"], yml: ["Y", "#a78bfa"], yaml: ["Y", "#a78bfa"],
  toml: ["T", "#9ca3af"], sh: ["$", "#4ade80"], json: ["{}", "#facc15"], jsonl: ["{}", "#facc15"], html: ["<>", "#f97316"],
  css: ["#", "#38bdf8"], js: ["JS", "#facc15"], txt: ["≡", "#9ca3af"], csv: ["≡", "#4ade80"] };

function loadMonaco() {
  if (IDE.ready) return IDE.ready;
  IDE.ready = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = `${MONACO}/loader.js`;
    s.onerror = () => reject(new Error("could not load the Monaco editor from the CDN (offline?)"));
    s.onload = () => {
      window.require.config({ paths: { vs: MONACO } });
      window.require(["vs/editor/editor.main"], () => {
        $("#ideEditor").innerHTML = "";
        IDE.editor = monaco.editor.create($("#ideEditor"), {
          readOnly: true, theme: "vs-dark", automaticLayout: true, fontSize: 13, minimap: { enabled: true },
          scrollBeyondLastLine: false, glyphMargin: true, stickyScroll: { enabled: false }, renderLineHighlight: "none", model: null,
        });
        IDE.deco = IDE.editor.createDecorationsCollection();
        resolve();
      });
    };
    document.head.appendChild(s);
  });
  return IDE.ready;
}

// ── close: go back to exactly where you were ─────────────────────────────────
function rememberBack() {
  const cur = $(".view.active");
  if (!cur || cur.id === "view-code") return;
  IDE.back = { tab: cur.id.replace("view-", ""), hash: location.hash, scroll: window.scrollY, node: S.selected, drawer: $("#drawer").classList.contains("open") };
}

function closeIde() {
  const b = IDE.back || { tab: "map", hash: "#map", scroll: 0, node: null };
  showTab(b.tab, false);
  history.replaceState(null, "", b.hash || `#${b.tab}`);
  requestAnimationFrame(() => {
    if (b.tab === "map" && b.node) { selectNode(b.node); if (b.drawer) renderDrawer(b.node); }   // same selection + panel
    window.scrollTo(0, b.scroll);
  });
}

async function initCode() {
  if (!IDE.tree) {
    const r = await (await fetch("/api/code/tree")).json();
    IDE.tree = r.tree;
    $("#ideRoot").textContent = r.root;
    $("#ideClose").addEventListener("click", closeIde);
    $("#ideFilter").addEventListener("input", (e) => { IDE.filter = e.target.value.trim().toLowerCase(); renderTree(); });
    renderTree();
  }
  loadMonaco().catch((e) => { $("#ideEditor").innerHTML = `<div class="ide-empty">${esc(e.message)}</div>`; });
}

// ── tree ─────────────────────────────────────────────────────────────────────
function matches(node) {
  if (!IDE.filter) return true;
  return node.type === "file" ? node.path.toLowerCase().includes(IDE.filter) : node.children.some(matches);
}

function renderTree() {
  const rows = [];
  const walk = (nodes, depth) => {
    for (const n of nodes) {
      if (!matches(n)) continue;
      const pad = `padding-left:${8 + depth * 14}px`;
      if (n.type === "dir") {
        const open = IDE.filter || IDE.expanded.has(n.path);
        rows.push(`<div class="ide-row" data-dir="${esc(n.path)}" style="${pad}"><span class="tw">${open ? "▾" : "▸"}</span>${esc(n.name)}</div>`);
        if (open) walk(n.children, depth + 1);
      } else {
        const ext = n.name.includes(".") ? n.name.split(".").pop() : "";
        const [ic, col] = ICON[ext] || (n.name.includes("Dockerfile") ? ["🐳", "#38bdf8"] : ["·", "#9ca3af"]);
        rows.push(`<div class="ide-row ${IDE.active === n.path ? "on" : ""}" data-file="${esc(n.path)}" style="${pad}">
          <span class="tw"></span><span class="ic" style="color:${col}">${ic}</span>${esc(n.name)}</div>`);
      }
    }
  };
  walk(IDE.tree, 0);
  const el = $("#ideTree");
  el.innerHTML = rows.join("");
  $$("[data-dir]", el).forEach((r) => r.addEventListener("click", () => {
    const p = r.dataset.dir;
    IDE.expanded.has(p) ? IDE.expanded.delete(p) : IDE.expanded.add(p);
    renderTree();
  }));
  $$("[data-file]", el).forEach((r) => r.addEventListener("click", () => openCode(r.dataset.file)));
}

function expandTo(path) {
  const parts = path.split("/");
  for (let i = 1; i < parts.length; i++) IDE.expanded.add(parts.slice(0, i).join("/"));
}

// ── files, tabs, highlight ───────────────────────────────────────────────────
async function openCode(path, opts = {}) {
  if (!$("#view-code").classList.contains("active")) showTab("code", false);
  await initCode();
  const q = new URLSearchParams({ path });
  if (opts.symbol) q.set("symbol", opts.symbol);
  if (opts.line) q.set("line", opts.line);
  const r = await fetch(`/api/code/file?${q}`);
  if (!r.ok) { toast(`Cannot open ${path}`, true); return; }
  const f = await r.json();
  try { await loadMonaco(); } catch { return; }

  let entry = IDE.files[path];
  if (!entry) {
    entry = IDE.files[path] = { path, model: monaco.editor.createModel(f.content, f.language) };
    IDE.open.push(path);
  } else if (entry.model.getValue() !== f.content) {
    entry.model.setValue(f.content);
  }
  entry.hl = f.highlight;
  entry.symbol = opts.symbol || null;
  entry.viewState = null;
  activate(path, true);
  expandTo(path);
  renderTree();
  $(`[data-file="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "nearest" });
  const tag = opts.symbol ? `@${opts.symbol}` : opts.line ? `:${opts.line}` : "";
  history.replaceState(null, "", `#code/${path}${tag}`);
}

function activate(path, fresh = false) {
  const prev = IDE.files[IDE.active];
  if (prev && prev.path !== path) prev.viewState = IDE.editor.saveViewState();
  IDE.active = path;
  const e = IDE.files[path];
  IDE.editor.setModel(e.model);
  IDE.deco.set(e.hl ? [{
    range: new monaco.Range(e.hl[0], 1, e.hl[1], 1),
    options: { isWholeLine: true, className: "code-hl", glyphMarginClassName: "code-hl-glyph",
               overviewRuler: { color: "#facc15", position: monaco.editor.OverviewRulerLane.Full } },
  }] : []);
  if (!fresh && e.viewState) IDE.editor.restoreViewState(e.viewState);
  else if (e.hl) { IDE.editor.revealLinesNearTop(e.hl[0], e.hl[1]); IDE.editor.setPosition({ lineNumber: e.hl[0], column: 1 }); }
  else IDE.editor.setScrollTop(0);
  renderTabs();
  const crumbs = path.split("/").map(esc).join(" › ");
  $("#ideCrumb").innerHTML = crumbs + (e.hl ? `  ▸ <b>${esc(e.symbol || "line")} (lines ${e.hl[0]}–${e.hl[1]})</b>` : "");
  $$(".ide-row[data-file]").forEach((r) => r.classList.toggle("on", r.dataset.file === path));
}

function renderTabs() {
  const el = $("#ideTabs");
  el.innerHTML = IDE.open.map((p) => `<div class="ide-tab ${p === IDE.active ? "on" : ""}" data-tab-file="${esc(p)}" title="${esc(p)}">
    ${esc(p.split("/").pop())}<span class="x" data-close="${esc(p)}">×</span></div>`).join("");
  $$("[data-tab-file]", el).forEach((t) => t.addEventListener("click", () => activate(t.dataset.tabFile)));
  $$("[data-close]", el).forEach((x) => x.addEventListener("click", (ev) => { ev.stopPropagation(); closeFile(x.dataset.close); }));
}

function closeFile(path) {
  const i = IDE.open.indexOf(path);
  IDE.open.splice(i, 1);
  IDE.files[path].model.dispose();
  delete IDE.files[path];
  if (IDE.active === path) {
    IDE.active = null;
    const next = IDE.open[Math.min(i, IDE.open.length - 1)];
    if (next) activate(next);
    else { IDE.editor.setModel(null); IDE.deco.set([]); $("#ideCrumb").innerHTML = ""; renderTabs(); renderTree(); }
  } else renderTabs();
}

/** `#code/app/agent.py@tool_loop` or `#code/dags/dag_01_ingest.py:12` */
function routeCode(rest) {
  if (!rest) { showTab("code", false); initCode(); return; }
  const m = rest.match(/^(.+?)(?:@([\w.]+)|:(\d+))?$/);
  openCode(m[1], { symbol: m[2], line: m[3] && Number(m[3]) });
}

/** Buttons that open code, for the map drawer and the task detail. */
function codeButtons(refs) {
  return (refs || []).map((r) => `<button class="btn sm code" data-code="${esc(r.path)}"
    ${r.symbol ? `data-symbol="${esc(r.symbol)}"` : ""} ${r.line ? `data-line="${r.line}"` : ""}>&lt;/&gt; ${esc(r.label)}</button>`).join("");
}
