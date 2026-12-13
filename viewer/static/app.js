/* System map viewer: architecture, pipelines (live + trigger), data previews. Vanilla JS, no build step. */
"use strict";

const S = { spec: null, status: {}, dags: { reachable: false, dags: {} }, mode: "both", selected: null, dataSource: null, task: {} };
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const SVGNS = "http://www.w3.org/2000/svg";

const SERVICES = [
  ["airflow", "Airflow", "airflow"], ["postgres", "Postgres", null], ["elasticsearch", "Elasticsearch", null],
  ["kibana", "Kibana", "kibana"], ["mlflow", "MLflow", "mlflow"], ["langfuse", "Langfuse", "langfuse"],
  ["api", "API", "api"], ["ui", "CX console", "ui"], ["llm", "LLM", null], ["lmstudio", "LM Studio", null],
];
const KIND_LABEL = { source: "Source", compute: "Pipeline", model: "ML / AI", store: "Store", serving: "Serving", ui: "UI", external: "External client" };
const probeName = (p) => (p === "llm" ? `LLM · ${S.spec.llm.provider}` : p);

// ── boot ─────────────────────────────────────────────────────────────────────
async function boot() {
  S.spec = await (await fetch("/api/architecture")).json();
  S.nodeById = Object.fromEntries(S.spec.nodes.map((n) => [n.id, n]));
  S.dagById = Object.fromEntries(S.spec.dags.map((d) => [d.id, d]));
  renderServices();
  renderMap();
  renderPipelines();
  renderDataList();
  bindChrome();
  routeFromHash();
  await refreshLive();
  setInterval(refreshLive, 5000);
}

function bindChrome() {
  $$(".tab").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $$("#modeSeg button").forEach((b) => b.addEventListener("click", () => {
    S.mode = b.dataset.mode;
    $$("#modeSeg button").forEach((x) => x.classList.toggle("on", x === b));
    $("#map").dataset.mode = S.mode;
    requestAnimationFrame(drawMapEdges);
  }));
  $("#labelsToggle").addEventListener("change", (e) => $("#mapEdges").classList.toggle("labels", e.target.checked));
  $("#drawerClose").addEventListener("click", closeDrawer);   // keeps the highlight
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if ($("#view-code").classList.contains("active")) { if (!e.target.closest?.(".monaco-editor")) closeIde(); }
    else if ($("#drawer").classList.contains("open")) closeDrawer();
    else selectNode(null);
  });
  window.addEventListener("hashchange", routeFromHash);
  new ResizeObserver(() => { drawMapEdges(); drawLineageEdges(); $$(".tgraph").forEach(drawTaskEdges); }).observe(document.body);
}

function showTab(tab, push = true) {
  if (tab === "code") rememberBack();
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${tab}`));
  if (tab !== "map") closeDrawer();
  if (push && !location.hash.startsWith(`#${tab}`)) history.replaceState(null, "", `#${tab}`);
  if (tab === "code") initCode();
  requestAnimationFrame(() => {
    if (tab === "map") drawMapEdges();
    if (tab === "pipelines") { drawLineageEdges(); $$(".tgraph").forEach(drawTaskEdges); }
  });
}

function routeFromHash() {
  const hash = location.hash.replace("#", "");
  if (hash === "code" || hash.startsWith("code/")) { routeCode(hash.slice(5)); return; }
  const [tab, arg] = hash.split("/");
  if (tab === "pipelines") { showTab("pipelines", false); if (arg) focusDag(arg); }
  else if (tab === "data") { showTab("data", false); openData(arg || Object.keys(S.spec.data_sources)[0], false); }
  else { showTab("map", false); if (arg && S.nodeById[arg]) selectNode(arg); }
}

// ── live state ───────────────────────────────────────────────────────────────
async function refreshLive() {
  const [st, dg] = await Promise.allSettled([fetch("/api/status").then((r) => r.json()), fetch("/api/dags").then((r) => r.json())]);
  if (st.status === "fulfilled") S.status = st.value;
  if (dg.status === "fulfilled") S.dags = dg.value;
  applyLive();
}

const taskState = (dagId, taskId) => S.dags.dags?.[dagId]?.tasks?.[taskId]?.state || "none";
const lastRun = (dagId) => S.dags.dags?.[dagId]?.runs?.[0];
const probeClass = (p) => (!p ? "" : S.status[p] ? (S.status[p].ok ? "ok" : "bad") : "unknown");

function applyLive() {
  paintLive(document);
  const anyUp = Object.values(S.status).some((s) => s.ok);
  $("#offlineBanner").classList.toggle("hidden", anyUp || !Object.keys(S.status).length);
  if (S.selected && $("#drawer").classList.contains("open")) renderDrawer(S.selected, true);
  $$(".tdetail[data-open]").forEach((el) => renderTaskDetail(el.dataset.open));
}

/** Pure class/text updates for live state inside `root`. Safe to call on any fragment. */
function paintLive(root) {
  $$("[data-probe]", root).forEach((el) => {
    const p = el.dataset.probe, dot = el.matches(".dot") ? el : $(".dot", el);
    if (dot) dot.className = `dot ${probeClass(p)}`;
    const s = S.status[p];
    if (s) el.title = `${probeName(p)}: ${s.ok ? "up" : "down"} — ${s.detail} (${s.ms} ms)`;
  });
  $$("[data-task]", root).forEach((el) => {
    const [d, t] = el.dataset.task.split(".");
    const st = taskState(d, t);
    el.className = el.className.replace(/\bst-\S+/g, "").trim() + ` st-${st}`;
    const label = $(".t-state", el);
    if (label) {
      const ti = S.dags.dags?.[d]?.tasks?.[t];
      label.textContent = st === "none" ? (S.dags.reachable ? "no runs yet" : "airflow offline") :
        st + (ti?.duration ? ` · ${ti.duration.toFixed(1)}s` : "");
    }
    el.title = `${el.dataset.task}: ${st === "none" ? "no state" : st}`;
  });
  $$("[data-dag-state]", root).forEach((el) => {
    const d = el.dataset.dagState, r = lastRun(d), info = S.dags.dags?.[d];
    el.className = el.className.replace(/\bst-\S+/g, "").trim() + ` st-${r?.state || "none"}`;
    const txt = $(".ctext", el);
    if (txt) txt.textContent = !S.dags.reachable ? "offline" : info && !info.deployed ? "not deployed" : r ? r.state : "never run";
  });
  $$("[data-runs]", root).forEach((el) => {
    const runs = (S.dags.dags?.[el.dataset.runs]?.runs || []).slice().reverse();
    el.innerHTML = `<span class="lbl">recent runs</span>` + (runs.length
      ? runs.map((r) => `<i class="r st-${r.state}" title="${esc(r.run_id)} · ${esc(r.state)}"></i>`).join("")
      : `<span class="lbl">—</span>`);
  });
  $$("[data-details]", root).forEach((b) => b.addEventListener("click", (e) => {
    e.stopPropagation();
    if (S.selected !== b.dataset.details) selectNode(b.dataset.details);
    renderDrawer(b.dataset.details);
  }));
  $$("[data-trigger]", root).forEach((b) => {
    const info = S.dags.dags?.[b.dataset.trigger];
    b.disabled = !S.dags.reachable || (info && !info.deployed);
    b.title = !S.dags.reachable ? "Airflow is not reachable" : info && !info.deployed ? "DAG not deployed in Airflow yet" : "Trigger a new run";
  });
  $$("[data-paused]", root).forEach((el) => {
    const info = S.dags.dags?.[el.dataset.paused];
    el.classList.toggle("hidden", !info?.deployed);
    el.textContent = info?.paused ? "paused (trigger unpauses)" : "active";
  });
}

// ── header services ──────────────────────────────────────────────────────────
function renderServices() {
  const local = S.spec.llm.provider === "local";
  $("#services").innerHTML = SERVICES.filter(([p]) => !(local && p === "lmstudio")).map(([p, name, link]) => {
    if (p === "llm") name = `LLM · ${S.spec.llm.provider}`;
    if (p === "lmstudio") name = "LM Studio (fallback)";
    return link
    ? `<a class="svc" data-probe="${p}" href="${esc(S.spec.links[link])}" target="_blank" rel="noopener"><span class="dot unknown"></span>${name}</a>`
    : `<span class="svc" data-probe="${p}"><span class="dot unknown"></span>${name}</span>`;
  }).join("");
}

// ── architecture map ─────────────────────────────────────────────────────────
const gridRow = (n) => (n.banner ? 1 : n.row + 2);

function renderMap() {
  const map = $("#map");
  map.dataset.mode = S.mode;
  S.spec.lanes.forEach((l) => map.append(h(
    `<div class="band ${l.id}" style="grid-row:${l.row + 2} / span ${l.span}"><div class="band-label">${esc(l.name)}<em>${esc(l.hint)}</em></div></div>`)));

  for (const n of S.spec.nodes) {
    const el = n.banner ? bannerNode(n) : cardNode(n);
    el.style.gridRow = gridRow(n);
    if (!n.banner) el.style.gridColumn = `${n.col + 1} / span ${n.span || 1}`;
    bindActions(el);
    el.addEventListener("click", (e) => { e.stopPropagation(); selectNode(S.selected === n.id ? null : n.id); });
    el.addEventListener("mouseenter", () => highlightEdges(n.id, true));
    el.addEventListener("mouseleave", () => highlightEdges(S.selected, false));
    map.append(el);
  }
  map.addEventListener("click", () => selectNode(null));
  buildMarkers($("#mapEdges"));
  requestAnimationFrame(drawMapEdges);
}

function lines(n) {
  return `<div class="n-line local"><span class="tag l">LOCAL</span><span class="v">${esc(n.local.tech)}</span></div>
          <div class="n-line prod"><span class="tag p">PROD</span><span class="v p">${esc(n.prod.tech)}</span></div>`;
}

function cardNode(n) {
  const bar = n.tasks?.length ? `<div class="taskbar">${n.tasks.map((t) => `<i data-task="${t}"></i>`).join("")}</div>` : "";
  const chips = (n.span || 1) > 1 && n.data?.length ? `<div class="n-tables">${["bronze", "silver", "gold", "meta"].map((layer) => {
    const ds = n.data.filter((d) => d.split(".")[1] === layer);
    return ds.length ? `<div class="n-layer"><span class="n-layer-name">${layer}</span>${ds.map((d) =>
      `<button class="n-tbl" data-open-data="${d}">${esc(d.split(".").slice(2).join("."))}</button>`).join("")}</div>` : "";
  }).join("")}</div>` : "";
  return h(`<div class="node k-${n.kind}-n" data-node="${n.id}" ${n.probe ? `data-probe="${n.probe}"` : ""}>
    <div class="n-head">${n.probe ? `<span class="dot unknown"></span>` : ""}<span class="n-name">${esc(n.name)}</span>
      <button class="n-details" data-details="${n.id}" title="Open the side panel">Details ›</button></div>
    ${lines(n)}${chips}${bar}</div>`);
}

function bannerNode(n) {
  const chips = S.spec.dags.map((d) =>
    `<button class="chip" data-dag-state="${d.id}" data-goto-dag="${d.id}"><span class="cdot"></span><span class="mono">${d.id}</span><span class="ctext">…</span></button>`).join("");
  const el = h(`<div class="node banner-node k-compute-n" data-node="${n.id}" data-probe="${n.probe}">
    <div class="n-head"><span class="dot unknown"></span><span class="n-name">${esc(n.name)}</span>
      <button class="n-details" data-details="${n.id}" title="Open the side panel">Details ›</button></div>
    <div class="b-lines">${lines(n)}</div><div class="chips">${chips}</div></div>`);
  $$("[data-goto-dag]", el).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); gotoDag(b.dataset.gotoDag); }));
  return el;
}

function buildMarkers(svg) {
  const defs = document.createElementNS(SVGNS, "defs");
  const colors = { def: "#aab3bf", data: "#0d9488", call: "#d97706", read: "#64748b", model: "#9333ea", in: "#0ea5e9" };
  for (const [k, c] of Object.entries(colors)) {
    defs.insertAdjacentHTML("beforeend",
      `<marker id="arr-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" fill="${c}"/></marker>`);
  }
  svg.append(defs);
}

/** Route edges on the map grid. Anchors on a shared side are spread out so arrows don't stack. */
function drawMapEdges() {
  const map = $("#map"), svg = $("#mapEdges");
  if (!map.offsetParent) return;
  $$(":scope > path, :scope > text", svg).forEach((x) => x.remove());
  const base = map.getBoundingClientRect();
  const R = {};
  $$("[data-node]", map).forEach((el) => {
    const r = el.getBoundingClientRect();
    R[el.dataset.node] = { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height };
  });
  const pos = (id) => S.nodeById[id];
  const sideOf = (a, b) => {
    const A = pos(a), B = pos(b);
    if (A.row === B.row) return Math.abs(A.col - B.col) === 1 ? [A.col < B.col ? "right" : "left", A.col < B.col ? "left" : "right"] : ["bottom", "bottom"];
    return B.row > A.row ? ["bottom", "top"] : ["top", "bottom"];
  };
  // collect per (node, side) to spread anchors
  const slots = {};
  const edges = S.spec.edges.map((e, i) => { const [sa, sb] = sideOf(e.from, e.to); return { ...e, i, sa, sb }; });
  for (const e of edges) {
    (slots[`${e.from}|${e.sa}`] ||= []).push({ e, end: "from", other: e.to });
    (slots[`${e.to}|${e.sb}`] ||= []).push({ e, end: "to", other: e.from });
  }
  const pt = {};
  for (const [key, list] of Object.entries(slots)) {
    const [id, side] = key.split("|"), r = R[id];
    const horiz = side === "top" || side === "bottom";
    list.sort((p, q) => (horiz ? cx(R[p.other]) - cx(R[q.other]) : cy(R[p.other]) - cy(R[q.other])));
    list.forEach((s, k) => {
      const f = (k + 1) / (list.length + 1);
      const p = side === "top" ? [r.x + r.w * f, r.y] : side === "bottom" ? [r.x + r.w * f, r.y + r.h]
        : side === "left" ? [r.x, r.y + r.h * f] : [r.x + r.w, r.y + r.h * f];
      pt[`${s.e.i}|${s.end}`] = p;
    });
  }
  for (const e of edges) {
    const [x1, y1] = pt[`${e.i}|from`], [x2, y2] = pt[`${e.i}|to`];
    let c1, c2;
    if (e.sa === "bottom" && e.sb === "bottom") {
      const dip = Math.min(64, 26 + 9 * Math.abs(pos(e.from).col - pos(e.to).col));
      c1 = [x1, y1 + dip]; c2 = [x2, y2 + dip];
    } else if (e.sa === "left" || e.sa === "right") {
      const dx = (x2 - x1) / 2; c1 = [x1 + dx, y1]; c2 = [x2 - dx, y2];
    } else {
      const dy = (y2 - y1) / 2; c1 = [x1, y1 + dy]; c2 = [x2, y2 - dy];
    }
    addPath(svg, [x1, y1], c1, c2, [x2, y2], e, `${e.from}>${e.to}`);
  }
  highlightEdges(S.selected, false);
}
const cx = (r) => r.x + r.w / 2, cy = (r) => r.y + r.h / 2;

function addPath(svg, p0, c1, c2, p3, e, key) {
  const p = document.createElementNS(SVGNS, "path");
  p.setAttribute("d", `M${p0} C${c1} ${c2} ${p3}`);
  p.setAttribute("class", e.kind || "data");
  p.setAttribute("marker-end", "url(#arr-def)");
  p.dataset.key = key;
  svg.append(p);
  if (e.label) {
    const t = document.createElementNS(SVGNS, "text");
    const mx = (p0[0] + 3 * c1[0] + 3 * c2[0] + p3[0]) / 8, my = (p0[1] + 3 * c1[1] + 3 * c2[1] + p3[1]) / 8;
    t.setAttribute("x", mx); t.setAttribute("y", my - 6);   // label sits above the line so short hops stay visible t.setAttribute("text-anchor", "middle");
    t.textContent = e.label; t.dataset.key = key;
    svg.append(t);
  }
}

function highlightEdges(id, hover) {
  const svg = $("#mapEdges");
  $$(":scope > path, :scope > text", svg).forEach((el) => {
    const [a, b] = el.dataset.key.split(">");
    const on = id && (a === id || b === id);
    const incoming = !!id && b === id;                  // arrow flowing INTO the selected node
    el.classList.toggle("hl", !!on);
    el.classList.toggle("in", incoming);
    if (el.tagName === "path") el.setAttribute("marker-end", `url(#arr-${incoming ? "in" : on ? el.classList[0] : "def"})`);
  });
  svg.classList.toggle("dim", !!id && !hover ? true : !!S.selected);
}

function selectNode(id) {
  S.selected = id;
  const nbrs = new Set(id ? [id, ...S.spec.edges.flatMap((e) => (e.from === id ? [e.to] : e.to === id ? [e.from] : []))] : []);
  $$("#map [data-node]").forEach((el) => {
    el.classList.toggle("sel", el.dataset.node === id);
    el.classList.toggle("faded", !!id && !nbrs.has(el.dataset.node));
  });
  $("#map").classList.toggle("focus", !!id);
  highlightEdges(id, false);
  if (id) {
    if ($("#drawer").classList.contains("open")) renderDrawer(id, true);   // panel already open: follow the selection
    history.replaceState(null, "", `#map/${id}`);
  }
  else { closeDrawer(); if (location.hash.startsWith("#map/")) history.replaceState(null, "", "#map"); }
}

function closeDrawer() { $("#drawer").classList.remove("open"); $("#drawer").setAttribute("aria-hidden", "true"); }

function renderDrawer(id, refresh = false) {
  const n = S.nodeById[id], body = $("#drawerBody");
  const st = n.probe && S.status[n.probe];
  const tasksByDag = {};
  (n.tasks || []).forEach((t) => { const [d, k] = t.split("."); (tasksByDag[d] ||= []).push(k); });
  const dagsHere = n.banner ? S.spec.dags.map((d) => d.id) : Object.keys(tasksByDag);
  const link = n.link && S.spec.links[n.link];

  body.className = `k-${n.kind}-n`;
  body.innerHTML = `
    <div class="d-kind">${KIND_LABEL[n.kind] || n.kind}</div>
    <h3>${esc(n.name)}</h3>
    <p class="d-what">${esc(n.what)}</p>
    <div class="cmp">
      <div><div class="lbl">LOCAL BUILD</div><div class="tech">${esc(n.local.tech)}</div><div class="det">${esc(n.local.detail)}</div></div>
      <div class="prodbox"><div class="lbl">PRODUCTION</div><div class="tech">${esc(n.prod.tech)}</div>
        <ul>${(n.prod.alts || []).map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
        <div class="why">${esc(n.prod.why || "")}</div></div>
    </div>
    ${n.probe ? `<div class="d-sec">Live status</div>
      <div class="d-row"><span class="dot ${probeClass(n.probe)}"></span><span class="grow"><b>${esc(probeName(n.probe))}</b>
        <span class="muted"> ${st ? esc(st.detail) : "checking…"}</span></span>${st ? `<span class="muted">${st.ms} ms</span>` : ""}</div>` : ""}
    ${dagsHere.length ? `<div class="d-sec">Pipelines</div>${dagsHere.map((d) => `
      <div class="d-row"><span class="chip" data-dag-state="${d}"><span class="cdot"></span><span class="ctext"></span></span>
        <span class="grow mono">${d}</span>
        <button class="btn sm" data-goto-dag="${d}">View</button>
        <button class="btn sm primary" data-trigger="${d}">▶ Trigger</button></div>
      ${(tasksByDag[d] || []).map((t) => `<div class="d-row" style="padding-left:18px"><span class="dot" style="background:var(--sc)" data-task="${d}.${t}"></span>
        <span class="grow mono">${t}</span><span class="muted">${esc(taskState(d, t) === "none" ? "—" : taskState(d, t))}</span></div>`).join("")}`).join("")}` : ""}
    ${n.data?.length ? `<div class="d-sec">Data</div>${n.data.map((ds) => `
      <div class="d-row"><span class="grow"><div class="mono">${esc(ds)}</div><div class="muted">prod: ${esc(S.spec.data_sources[ds].prod)}</div></span>
        <button class="btn sm" data-open-data="${ds}">View data</button></div>`).join("")}` : ""}
    ${S.spec.node_code?.[id]?.length ? `<div class="d-sec">Code</div><div class="actions">${codeButtons(S.spec.node_code[id])}</div>` : ""}
    ${link ? `<div class="d-sec">Open</div><div class="actions"><a class="btn" href="${esc(link)}" target="_blank" rel="noopener">Open ${esc(n.link)} ↗</a></div>` : ""}`;
  bindActions(body);
  paintLive(body);
  if (!refresh) { $("#drawer").classList.add("open"); $("#drawer").setAttribute("aria-hidden", "false"); }
}

function bindActions(root) {
  $$("[data-goto-dag]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); gotoDag(b.dataset.gotoDag); }));
  $$("[data-trigger]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); triggerDag(b.dataset.trigger, b); }));
  $$("[data-open-data]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); showTab("data"); openData(b.dataset.openData); }));
  $$("[data-code]", root).forEach((b) => b.addEventListener("click", (e) => {
    e.stopPropagation();
    openCode(b.dataset.code, { symbol: b.dataset.symbol, line: b.dataset.line && Number(b.dataset.line) });
  }));
  $$("[data-goto-node]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); showTab("map"); requestAnimationFrame(() => selectNode(b.dataset.gotoNode)); }));
}

// ── pipelines ────────────────────────────────────────────────────────────────
const LINEAGE = {   // grid placement [col, row, rowSpan]
  dag_01_ingest: [1, 1, 2], silver_ready: [2, 1, 2], dag_02_anomalies: [3, 1, 1], gold_published: [4, 1, 1],
  dag_06_weekly_briefing: [7, 1, 1],
  dag_03_build_kb: [3, 2, 1], kb_ready: [4, 2, 1], dag_04_train_classifier: [5, 2, 1],
  champion_registered: [6, 2, 1], dag_05_evaluate: [7, 2, 1],
};

function renderPipelines() {
  const lin = $("#lineage");
  buildMarkers($("#lineageEdges"));
  const consumed = new Set(S.spec.dags.flatMap((d) => d.triggers_on));
  for (const ds of S.spec.datasets) {
    const [c, r, s] = LINEAGE[ds] || [1, 1, 1];
    const el = h(`<div class="ds ${consumed.has(ds) ? "" : "terminal"}" data-lin="${ds}" title="Airflow Dataset">${ds}</div>`);
    el.style.gridArea = `${r} / ${c} / span ${s} / span 1`;
    lin.append(el);
  }
  for (const d of S.spec.dags) {
    const [c, r, s] = LINEAGE[d.id];
    const el = h(`<div class="lin-dag" data-lin="${d.id}">
      <div class="ld-id">${d.id}</div><div class="ld-title">${esc(d.title)}</div>
      ${d.triggers_on.length ? "" : `<div class="ld-sched">${esc(d.schedule)}</div>`}
      <div class="ld-foot"><span class="chip" data-dag-state="${d.id}"><span class="cdot"></span><span class="ctext">…</span></span>
      <button class="btn sm primary" data-trigger="${d.id}">▶</button></div></div>`);
    el.style.gridArea = `${r} / ${c} / span ${s} / span 1`;
    el.addEventListener("click", () => focusDag(d.id));
    lin.append(el);
  }
  bindActions(lin);

  const cards = $("#dagCards");
  for (const d of S.spec.dags) cards.append(dagCard(d));
}

function drawLineageEdges() {
  const lin = $("#lineage"), svg = $("#lineageEdges");
  if (!lin.offsetParent) return;
  $$(":scope > path, :scope > text", svg).forEach((x) => x.remove());
  const base = lin.getBoundingClientRect();
  const box = (id) => { const r = $(`[data-lin="${id}"]`, lin).getBoundingClientRect(); return { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height }; };
  for (const d of S.spec.dags) {
    for (const ds of d.emits) lrPath(svg, box(d.id), box(ds), { kind: "model" }, `${d.id}>${ds}`);
    for (const ds of d.triggers_on) lrPath(svg, box(ds), box(d.id), { kind: "model" }, `${ds}>${d.id}`);
  }
}

function lrPath(svg, a, b, e, key) {
  const p0 = [a.x + a.w, a.y + a.h / 2], p3 = [b.x, b.y + b.h / 2], dx = (p3[0] - p0[0]) / 2;
  addPath(svg, p0, [p0[0] + dx, p0[1]], [p3[0] - dx, p3[1]], p3, e, key);
}

function levels(dag) {
  const lv = {}, by = Object.fromEntries(dag.tasks.map((t) => [t.id, t]));
  const L = (id) => (lv[id] ??= by[id].deps.length ? 1 + Math.max(...by[id].deps.map(L)) : 0);
  dag.tasks.forEach((t) => L(t.id));
  return lv;
}

function dagCard(d) {
  const lv = levels(d), cols = Math.max(...Object.values(lv)) + 1;
  const perLevel = {}; d.tasks.forEach((t) => (perLevel[lv[t.id]] ||= []).push(t));
  const maxRows = Math.max(...Object.values(perLevel).map((x) => x.length));
  const boxes = d.tasks.map((t) => {
    const group = perLevel[lv[t.id]], idx = group.indexOf(t);
    const row = group.length === 1 ? `1 / span ${maxRows}` : `${idx + 1}`;
    return `<div class="tbox" data-task="${d.id}.${t.id}" data-tid="${t.id}" style="grid-column:${lv[t.id] + 1};grid-row:${row}">
      <div class="t-id">${t.id}</div><div class="t-state">—</div></div>`;
  }).join("");
  const card = h(`<div class="dag-card" id="card-${d.id}">
    <div class="dag-head">
      <div class="dh-main"><div class="dh-id">${d.id}</div><h3>${esc(d.title)}</h3><p>${esc(d.doc)}</p>
        <div class="dag-meta">${d.tags.map((t) => `<span class="pill tag">${t}</span>`).join("")}
          <span class="pill">${esc(d.schedule)}</span>
          ${d.triggers_on.map((x) => `<span class="pill ds-in">← ${x}</span>`).join("")}
          ${d.emits.map((x) => `<span class="pill ds-out">→ ${x}</span>`).join("")}
          <span class="pill hidden" data-paused="${d.id}"></span></div></div>
      <div class="dag-actions">
        <div style="display:flex;gap:8px">
          <a class="btn" href="${esc(S.spec.links.airflow)}/dags/${d.id}/grid" target="_blank" rel="noopener">Open in Airflow ↗</a>
          <button class="btn primary" data-trigger="${d.id}">▶ Trigger run</button></div>
        <div class="runs" data-runs="${d.id}"></div>
        <span class="chip" data-dag-state="${d.id}"><span class="cdot"></span><span class="ctext">…</span></span>
      </div>
    </div>
    <div class="dag-body">
      <div class="tgraph-wrap"><div class="tgraph" data-dag="${d.id}" style="grid-template-columns:repeat(${cols}, auto)">
        <svg class="edges"></svg>${boxes}</div></div>
      <div class="tdetail" id="td-${d.id}"><div class="empty">Click a task to see what it does, where it sits in the architecture, and its output data.</div></div>
    </div></div>`);
  buildMarkers($("svg", card));
  $$(".tbox", card).forEach((b) => b.addEventListener("click", () => {
    $$(".tbox", card).forEach((x) => x.classList.toggle("sel", x === b));
    renderTaskDetail(`${d.id}.${b.dataset.tid}`);
  }));
  bindActions(card);
  return card;
}

function drawTaskEdges(g) {
  if (!g.offsetParent) return;
  const svg = $("svg", g); $$(":scope > path", svg).forEach((x) => x.remove());
  const dag = S.dagById[g.dataset.dag], base = g.getBoundingClientRect();
  const box = (id) => { const r = $(`[data-tid="${id}"]`, g).getBoundingClientRect(); return { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height }; };
  for (const t of dag.tasks) for (const dep of t.deps) lrPath(svg, box(dep), box(t.id), { kind: "call" }, `${dep}>${t.id}`);
  $$(":scope > path", svg).forEach((p) => p.setAttribute("marker-end", "url(#arr-def)"));
}

function renderTaskDetail(key) {
  const [dagId, tid] = key.split(".");
  const t = S.dagById[dagId].tasks.find((x) => x.id === tid), node = S.nodeById[t.node];
  const ti = S.dags.dags?.[dagId]?.tasks?.[tid], run = lastRun(dagId);
  const el = $(`#td-${dagId}`);
  el.dataset.open = key;
  const logUrl = run ? `${S.spec.links.airflow}/dags/${dagId}/grid?dag_run_id=${encodeURIComponent(run.run_id)}&task_id=${tid}&tab=logs` : null;
  el.innerHTML = `<h4>${tid}</h4><p>${esc(t.what)}</p>
    <div class="kv"><span>state</span><span>${esc(ti?.state || "—")}${ti?.try ? ` (try ${ti.try})` : ""}</span>
      <span>duration</span><span>${ti?.duration ? ti.duration.toFixed(1) + " s" : "—"}</span>
      <span>local</span><span>${esc(node.local.tech)}</span>
      <span>prod</span><span style="color:var(--prod)">${esc(node.prod.tech)}</span>
      <span>run by hand</span><span><code>${esc(taskCmd(key))}</code></span></div>
    <div class="actions">${codeButtons(S.spec.task_code?.[key])}</div>
    <div class="actions">
      <button class="btn sm" data-goto-node="${node.id}">Show on map</button>
      ${t.outputs.map((o) => `<button class="btn sm" data-open-data="${o}">View ${esc(o.split(".").slice(1).join("."))}</button>`).join("")}
      ${logUrl ? `<a class="btn sm" href="${esc(logUrl)}" target="_blank" rel="noopener">Logs ↗</a>` : ""}
    </div>`;
  bindActions(el);
  paintLive(el);
}

function taskCmd(key) {
  const ref = (S.spec.task_code?.[key] || []).find((r) => r.label === "Task code");
  return ref ? `python -m ${ref.path.replace(/\.py$/, "").replaceAll("/", ".")}${ref.symbol ? " " + ref.symbol : ""}` : "—";
}

function gotoDag(id) { showTab("pipelines"); requestAnimationFrame(() => focusDag(id)); }

function focusDag(id) {
  const card = $(`#card-${id}`);
  if (!card) return;
  history.replaceState(null, "", `#pipelines/${id}`);
  card.scrollIntoView({ behavior: "smooth", block: "start" });
  card.classList.remove("flash"); void card.offsetWidth; card.classList.add("flash");
}

async function triggerDag(id, btn) {
  btn.disabled = true;
  try {
    const r = await fetch(`/api/dags/${id}/trigger`, { method: "POST" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.statusText);
    toast(`Triggered ${id} · ${j.run_id}`);
    setTimeout(refreshLive, 800);
  } catch (e) {
    toast(`Could not trigger ${id}: ${e.message}`, true);
  } finally { setTimeout(() => paintLive(document), 1000); }
}

// ── data explorer ────────────────────────────────────────────────────────────
function renderDataList() {
  const groups = {};
  for (const [id, s] of Object.entries(S.spec.data_sources)) (groups[s.group] ||= []).push([id, s]);
  $("#dataList").innerHTML = Object.entries(groups).map(([g, items]) => `<div class="dl-group">${esc(g)}</div>` +
    items.map(([id, s]) => `<button class="dl-item" data-ds="${id}">${esc(id.split(".").slice(1).join("."))}<span class="eng">${{ postgres: "pg", elasticsearch: "es", mlflow: "mlflow", delta: "delta" }[s.engine]}</span></button>`).join("")).join("");
  $$(".dl-item").forEach((b) => b.addEventListener("click", () => openData(b.dataset.ds)));
}

async function openData(id, push = true) {
  const src = S.spec.data_sources[id];
  if (!src) return;
  S.dataSource = id;
  if (push) history.replaceState(null, "", `#data/${id}`);
  $$(".dl-item").forEach((b) => b.classList.toggle("on", b.dataset.ds === id));
  const filterable = src.columns.includes("subscriber_id");
  const where = src.engine === "postgres" ? `Postgres <code>${src.schema}.${src.table}</code>`
    : src.engine === "delta" ? `Delta table <code>lakehouse/${src.path}</code>`
    : src.engine === "elasticsearch" ? `Elasticsearch index <code>${src.index}</code>` : `MLflow ${src.kind}`;
  const writers = S.spec.dags.flatMap((d) => d.tasks.filter((t) => t.outputs.includes(id)).map((t) => `${d.id}.${t.id}`));
  $("#dataMain").innerHTML = `
    <div class="dm-head"><div class="grow"><h3>${esc(id)}</h3>
      <div class="dm-sub">${where} · in production: <b>${esc(src.prod)}</b></div>
      ${writers.length ? `<div class="dm-sub">written by ${writers.map((w) => `<a href="#pipelines/${w.split(".")[0]}"><code>${w}</code></a>`).join(" ")}</div>` : ""}</div>
      <div class="dm-controls">
        ${filterable ? `<input id="subFilter" placeholder="subscriber_id filter" value="${esc(S.subFilter || "")}">` : ""}
        <button class="btn" id="dataRefresh">Refresh</button></div></div>
    <div id="dataBody"><div class="dm-empty">Loading…</div></div>
    ${src.engine === "delta" ? `<div class="d-sec" style="padding:0 16px">Versions · DESCRIBE HISTORY</div><div id="deltaHistory"><div class="dm-empty">Loading…</div></div>` : ""}`;
  $("#dataRefresh").addEventListener("click", () => loadData(id));
  const f = $("#subFilter");
  if (f) f.addEventListener("keydown", (e) => { if (e.key === "Enter") { S.subFilter = f.value.trim(); loadData(id); } });
  loadData(id);
  if (src.engine === "delta") loadHistory(id);
}

async function loadHistory(id) {
  let j;
  try { j = await (await fetch(`/api/delta-history/${id}`)).json(); } catch (e) { j = { ok: false, error: e.message }; }
  const el = $("#deltaHistory");
  if (!el || S.dataSource !== id) return;
  if (!j.ok) { el.innerHTML = `<div class="dm-empty">${esc(j.error)}</div>`; return; }
  const m = (o) => (o ? Object.entries(o).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ") : "");
  el.innerHTML = `<div class="tbl-wrap" style="max-height:320px"><table class="data"><thead><tr><th>version</th><th>timestamp</th><th>operation</th><th>parameters</th><th>metrics</th></tr></thead>
    <tbody>${j.history.map((h) => `<tr><td class="num">${h.version ?? ""}</td><td>${esc(h.timestamp)}</td><td><b>${esc(h.operation)}</b></td>
      <td title="${esc(m(h.parameters))}">${esc(m(h.parameters))}</td><td title="${esc(m(h.metrics))}">${esc(m(h.metrics))}</td></tr>`).join("")}</tbody></table></div>`;
}

async function loadData(id) {
  const src = S.spec.data_sources[id], body = $("#dataBody");
  const f = $("#subFilter"); if (f) S.subFilter = f.value.trim();
  const q = new URLSearchParams({ limit: 100 }); if (f && S.subFilter) q.set("subscriber_id", S.subFilter);
  body.innerHTML = `<div class="dm-empty">Loading…</div>`;
  let j;
  try { j = await (await fetch(`/api/data/${id}?${q}`)).json(); } catch (e) { j = { ok: false, error: e.message, columns: src.columns, rows: [] }; }
  if (S.dataSource !== id) return;
  if (!j.ok) {
    body.innerHTML = `<div class="dm-err"><b>No live data.</b> ${esc(j.error)}</div>
      <div class="d-sec" style="padding:0 16px">Expected columns</div>
      <div class="schema">${src.columns.map((c) => `<span>${esc(c)}</span>`).join("")}</div>`;
    return;
  }
  const fmt = (v) => v === null || v === undefined ? `<span style="color:var(--ink-3)">null</span>`
    : typeof v === "object" ? esc(JSON.stringify(v)) : esc(v);
  body.innerHTML = `<div class="dm-stat">${j.total != null ? `<b>${Number(j.total).toLocaleString()}</b> rows` : ""} · showing ${j.rows.length}${j.delta_version != null ? ` · Delta version <b>${j.delta_version}</b>` : ""}${S.subFilter && $("#subFilter") ? ` · subscriber_id = <code>${esc(S.subFilter)}</code>` : ""}</div>
    ${j.rows.length ? `<div class="tbl-wrap"><table class="data"><thead><tr>${j.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${j.rows.map((r) => `<tr>${r.map((v) => `<td class="${typeof v === "number" ? "num" : ""}" title="${esc(typeof v === "object" ? JSON.stringify(v) : v)}">${fmt(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
      : `<div class="dm-empty">Table exists but is empty.</div>`}`;
}

// ── misc ─────────────────────────────────────────────────────────────────────
function toast(msg, err = false) {
  const t = h(`<div class="toast ${err ? "err" : ""}">${esc(msg)}</div>`);
  $("#toasts").append(t); setTimeout(() => t.remove(), 4200);
}

boot();
