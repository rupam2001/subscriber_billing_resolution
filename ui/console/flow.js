// Request flow: how one /suggest request moved through the system, as a graph (with parallel branches and the
// model ⇄ tools loop) and as a timeline (waterfall on a shared time axis). Built from the response's `timeline`.
// Uses helpers from console.js ($, $$, esc, inr, CODES, ANOMALY), which are defined before any of this runs.

const KIND = {
  input: ["Input", "#64748b"], llm: ["Model call", "#9333ea"], code: ["Code", "#475569"], search: ["Search", "#0d9488"],
  tool: ["Tool call", "#2563eb"], output: ["Answer", "#16a34a"], guard: ["Guardrail", "#d97706"], store: ["Store", "#334155"],
};
const TOOL_TECH = {
  get_subscriber_ledger: "Elasticsearch · ledger index", get_billing_anomalies: "Postgres · gold.subscriber_anomalies",
  get_plan_offer_details: "Postgres · ref.plans / ref.offers", search_similar_tickets: "Elasticsearch · hybrid KB search",
};
const msFmt = (ms) => ms == null ? "" : ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : ms + " ms";

// ── build the graph model from a response ─────────────────────────────────
// rows: each row is a list of nodes (more than one = ran in parallel); `loop` marks the model ⇄ tools section
function flowModel(res, t) {
  const ev = res.timeline || [];
  const find = (name) => ev.find((e) => e.name === name) || {};
  const rows = [];
  const mask = find("Mask PII");
  rows.push([{ id: "msg", kind: "input", title: "Customer message", tech: mask.changed ? "PII masked before anything else" : "PII check: nothing to mask", evi: ev.indexOf(mask),
    out: res.complaint_masked || t.complaint_text, ms: mask.ms, detail: () => detailMsg(res, t) }]);
  const sc = find("Injection + scope screen"), cl = find("Classify");
  const c = res.classification;
  rows.push([
    { id: "screen", kind: "llm", title: "Injection + scope screen", tech: "fast model + rules", ms: sc.ms, evi: ev.indexOf(sc),
      out: res.screen.injection ? "⚠️ instruction-like text found" : res.screen.in_scope ? "in scope, no injection" : "out of scope",
      warn: res.screen.injection || !res.screen.in_scope, detail: () => detailScreen(res) },
    { id: "classify", kind: c.source === "llm" ? "llm" : "code", title: "Classify", tech: c.source === "llm" ? "fast model, structured output" : "TF-IDF fallback (MLflow champion)",
      ms: cl.ms, evi: ev.indexOf(cl), out: `${ANOMALY[c.category] || c.category.replace(/_/g, " ")} · ${Math.round(c.confidence * 100)}%`, detail: () => detailClassify(res) },
  ]);
  if (res.outcome === "refused") {
    rows.push([{ id: "answer", kind: "output", title: "Refused", tech: "fixed refusal, no lookups", out: "Out of scope for this customer's billing", detail: () => detailAnswer(res) }]);
  } else {
    const rt = find("Hybrid retrieval");
    rows.push([{ id: "retrieve", kind: "search", title: "Hybrid retrieval", tech: "BM25 + vector → RRF → cross-encoder rerank", ms: rt.ms, evi: ev.indexOf(rt),
      out: `${res.retrieved_tickets.length} similar tickets${rt.category_filter ? " · filter " + rt.category_filter.replace(/_/g, " ") : " · no filter"}`,
      detail: () => detailRetrieve(res) }]);
    const turns = ev.filter((e) => e.kind === "llm" && e.step);
    const loop = [];
    turns.forEach((tu) => {
      loop.push([{ id: "turn-" + tu.step + (tu.name === "JSON retry" ? "r" : ""), kind: "llm", title: tu.name, tech: tu.model, ms: tu.ms, evi: ev.indexOf(tu),
        out: tu.asked_for.length ? `asks for ${tu.asked_for.length} tool${tu.asked_for.length > 1 ? "s" : ""}` : "writes the final answer",
        tokens: `${tu.input_tokens} in · ${tu.output_tokens} out`, detail: () => detailTurn(res, tu) }]);
      const tools = ev.filter((e) => e.kind === "tool" && e.step === tu.step && tu.name !== "JSON retry");
      if (tools.length) loop.push(tools.map((tl, i) => {
        const call = res.tool_calls.filter((x) => x.step === tu.step)[i] || {};
        return { id: `tool-${tu.step}-${i}`, kind: "tool", title: tl.name.replace(/_/g, " "), tech: TOOL_TECH[tl.name] || "tool", ms: tl.ms, evi: ev.indexOf(tl),
          out: tl.error ? "❌ " + String(call.result).slice(0, 60) : tl.rows != null ? `${tl.rows} row${tl.rows === 1 ? "" : "s"} back` : "details back",
          args: call.arguments, warn: tl.error, detail: () => detailTool(call, tl) };
      }));
    });
    if (!turns.length) loop.push([{ id: "turn-x", kind: "llm", title: "Model + tools", tech: "no model turn recorded", out: res.outcome }]);
    rows.push({ loop, label: `Agent loop · ${turns.length} model turn${turns.length === 1 ? "" : "s"} · ${res.tool_calls.length} tool call${res.tool_calls.length === 1 ? "" : "s"}` });
    const s = res.suggestion;
    rows.push([{ id: "answer", kind: "output", title: "Suggestion (validated JSON)", tech: "Pydantic schema", out: `${s.resolution_code} · ${Math.round(s.confidence * 100)}%`,
      warn: res.outcome !== "ok", detail: () => detailAnswer(res) }]);
    const g = find("Guardrails");
    rows.push([{ id: "guard", kind: "guard", title: "Guardrails", tech: "citations exist for this customer · injection → review", ms: g.ms, evi: ev.indexOf(g),
      out: res.flags.guardrail.length ? `${res.flags.guardrail.length} issue(s) · human review` : s.needs_human_review ? "all sources ok · human review" : "all sources verified",
      warn: res.flags.guardrail.length > 0 || s.needs_human_review, detail: () => detailGuard(res) }]);
  }
  const a = find("Audit row");
  rows.push([{ id: "audit", kind: "store", title: "Audit + trace", tech: "Postgres audit.requests · Langfuse", ms: a.ms, evi: ev.indexOf(a), out: "request " + res.request_id,
    detail: () => detailAudit(res) }]);
  return rows;
}

// skeleton while the request runs: same shapes, states advance on a timer
function flowSkeleton() {
  const n = (id, kind, title, tech) => ({ id, kind, title, tech, out: "" });
  return [
    [n("msg", "input", "Customer message", "mask PII")],
    [n("screen", "llm", "Injection + scope screen", "fast model + rules"), n("classify", "llm", "Classify", "fast model")],
    [n("retrieve", "search", "Hybrid retrieval", "BM25 + vector → RRF → rerank")],
    { loop: [[n("turn", "llm", "Model turns", "main model")], [n("tools", "tool", "Tool calls", "ledger · anomalies · plans")]], label: "Agent loop" },
    [n("guard", "guard", "Guardrails", "verify every source")],
    [n("audit", "store", "Audit + trace", "Postgres · Langfuse")],
  ];
}

// ── render ────────────────────────────────────────────────────────────────
function nodeHtml(n, state) {
  const [kname, color] = KIND[n.kind] || ["", "#999"];
  return `<button class="f-node ${state || ""} ${n.warn ? "warn" : ""}" data-node="${esc(n.id)}" style="--k:${color}" ${n.detail ? "" : "disabled"}>
    <div class="f-top"><span class="f-kind">${esc(kname)}</span>${n.ms != null ? `<span class="f-ms">${msFmt(n.ms)}</span>` : ""}</div>
    <div class="f-title">${esc(n.title)}</div>
    <div class="f-tech">${esc(n.tech || "")}</div>
    ${n.args ? `<div class="f-args">${esc(Object.entries(n.args).filter(([, v]) => v !== "" && v != null).map(([k, v]) => `${k}=${v}`).join(", "))}</div>` : ""}
    ${n.out ? `<div class="f-out">${esc(n.out)}</div>` : ""}
    ${n.tokens ? `<div class="f-tok">${esc(n.tokens)}</div>` : ""}
  </button>`;
}
function rowHtml(row, states) {
  if (row.length === 1) return `<div class="f-row">${nodeHtml(row[0], states[row[0].id])}</div>`;
  return `<div class="f-par"><span class="f-par-l">in parallel</span><div class="f-row">${row.map((n) => nodeHtml(n, states[n.id])).join("")}</div></div>`;
}
const CONN = `<div class="f-conn"></div>`;
function flowHtml(rows, states = {}) {
  return `<div class="flow">${rows.map((r) => r.loop
    ? `<div class="f-loop"><span class="f-loop-l">↻ ${esc(r.label)}</span>${r.loop.map((x) => rowHtml(x, states)).join(CONN)}</div>`
    : rowHtml(r, states)).join(CONN)}</div>`;
}

function wfTotal(res) {
  const ev = res.timeline || [];
  return Math.max(res.latency_ms, ...ev.map((e) => e.start_ms + e.ms), 1);
}
function waterfallHtml(res) {
  const ev = res.timeline || [];
  const total = Math.max(res.latency_ms, ...ev.map((e) => e.start_ms + e.ms), 1);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => `<span style="left:${f * 100}%">${msFmt(Math.round(total * f))}</span>`).join("");
  return `<div class="wf">
    <div class="wf-axis"><div></div><div class="wf-ticks">${ticks}<i class="wf-cursor" hidden></i></div></div>
    ${ev.map((e) => {
      const [, color] = KIND[e.kind] || ["", "#999"];
      const left = (e.start_ms / total) * 100, width = Math.max((e.ms / total) * 100, 0.4);
      const label = e.kind === "tool" ? "↳ " + e.name.replace(/_/g, " ") : e.name;
      const extra = e.kind === "llm" && e.input_tokens != null ? ` · ${e.input_tokens}→${e.output_tokens} tok` : e.rows != null ? ` · ${e.rows} rows` : "";
      return `<div class="wf-row ${e.kind === "tool" ? "sub" : ""}" data-evi="${ev.indexOf(e)}">
        <div class="wf-label" title="${esc(e.name)}">${esc(label)}</div>
        <div class="wf-track"><div class="wf-bar" style="left:${left}%;width:${width}%;--k:${color}"></div>
          <span class="wf-ms" style="${left + width > 70 ? `right:calc(${100 - left}% + 6px)` : `left:calc(${left + width}% + 6px)`}">${msFmt(e.ms)}${esc(extra)}</span></div>
      </div>`;
    }).join("")}
    <div class="wf-foot">Total ${msFmt(res.latency_ms)} · bars that overlap ran at the same time · rate-limit waits show up as long model bars</div>
  </div>`;
}

function legendHtml() {
  return `<div class="f-legend">${["input", "llm", "search", "tool", "output", "guard", "store"].map((k) =>
    `<span><i style="background:${KIND[k][1]}"></i>${KIND[k][0]}</span>`).join("")}</div>`;
}

// the card shown under the suggestion: Flow / Timeline / Steps, plus a debugger that replays the recorded request
// one step at a time (◀ ▶, keyboard ← → Home End, Space = play/pause)
function flowCard(res, t, stepsHtml = "") {
  const rows = flowModel(res, t);
  // execution order = the graph read top to bottom; remember which nodes ran side by side
  const order = [];
  const peers = {};
  const addRow = (row) => { row.forEach((n) => { peers[n.id] = row.filter((x) => x !== n).map((x) => x.title); order.push(n); }); };
  rows.forEach((r) => (r.loop ? r.loop.forEach(addRow) : addRow(r)));
  const byId = Object.fromEntries(order.map((n) => [n.id, n]));
  const total = wfTotal(res);
  const view = localStorage.getItem("cx.flowView") || "graph";
  const autoDebug = localStorage.getItem("cx.debugAuto") === "1";

  const html = `<div class="card flow-card" id="flowCard">
    <div class="f-head">
      <h3>Request flow <span class="f-total">${msFmt(res.latency_ms)} · ${order.length} steps</span></h3>
      <div class="f-head-r">
        <button class="btn sm" id="dbgStart" title="Replay this request one step at a time">🐞 Step through</button>
        <div class="seg sm" id="flowSeg">
          <button class="seg-b ${view === "graph" ? "active" : ""}" data-v="graph">Flow</button>
          <button class="seg-b ${view === "wf" ? "active" : ""}" data-v="wf">Timeline</button>
          <button class="seg-b ${view === "list" ? "active" : ""}" data-v="list">Steps</button>
        </div>
      </div>
    </div>
    <div class="dbg" id="dbg" hidden>
      <button class="btn sm" data-d="first" title="Restart (Home)">⏮</button>
      <button class="btn sm" data-d="prev" title="Step back (←)">◀ Back</button>
      <button class="btn sm primary" data-d="next" title="Step (→)">Step ▶</button>
      <button class="btn sm" data-d="last" title="Jump to the end (End)">⏭</button>
      <span class="dbg-sep"></span>
      <button class="btn sm" data-d="play" title="Play / pause (Space)">▶ Play</button>
      <select id="dbgSpeed" title="Auto-play speed">
        <option value="3000">slow</option><option value="1500" selected>normal</option><option value="700">fast</option>
      </select>
      <span class="dbg-pos" id="dbgPos"></span>
      <label class="dbg-auto" title="Open every new suggestion in step mode"><input type="checkbox" id="dbgAuto" ${autoDebug ? "checked" : ""}> always</label>
      <button class="btn ghost sm" data-d="exit" title="Exit (Esc)">✕ Exit</button>
      <div class="dbg-track" id="dbgTrack">${order.map((n, i) =>
        `<button class="dbg-dot" data-i="${i}" title="${i + 1}. ${esc(n.title)}" style="--k:${KIND[n.kind][1]}"></button>`).join("")}</div>
    </div>
    ${legendHtml()}
    <div id="flowBody" ${view === "graph" ? "" : "hidden"}>${flowHtml(rows)}<p class="f-hint">Click a box to see what went in and what came out, or 🐞 step through the request.</p></div>
    <div id="wfBody" ${view === "wf" ? "" : "hidden"}>${waterfallHtml(res)}</div>
    <div id="listBody" ${view === "list" ? "" : "hidden"}>${stepsHtml}</div>
    <div class="f-detail" id="flowDetail" hidden></div>
  </div>`;

  // ── detail panel (also used by the debugger, which adds step info and "next") ──
  const detailHtml = (n, dbgIdx) => {
    const step = dbgIdx != null;
    const ev = (res.timeline || [])[n.evi];
    const next = step ? order[dbgIdx + 1] : null;
    return `<div class="f-d-head">
        ${step ? `<span class="dbg-step">Step ${dbgIdx + 1}/${order.length}</span>` : ""}
        <span class="f-kind" style="--k:${KIND[n.kind][1]}">${esc(KIND[n.kind][0])}</span>
        <b>${esc(n.title)}</b><span class="f-tech">${esc(n.tech || "")}</span>
        ${n.ms != null ? `<span class="f-ms">${msFmt(n.ms)}${ev ? ` · started at ${msFmt(ev.start_ms)}` : ""}</span>` : ""}
        ${step ? "" : `<button class="btn ghost sm" id="fdClose" style="margin-left:auto">✕</button>`}
      </div>
      ${peers[n.id]?.length ? `<div class="dbg-par">⇉ Ran in parallel with ${peers[n.id].map((x) => `<b>${esc(x)}</b>`).join(", ")}</div>` : ""}
      ${step && n.out ? `<div class="dbg-out"><span>Result</span>${esc(n.out)}</div>` : ""}
      ${n.detail ? n.detail() : ""}
      ${step ? `<div class="dbg-next">${next ? `Next: <b>${esc(next.title)}</b> <kbd>→</kbd>` : "End of request. <kbd>Home</kbd> to restart"}</div>` : ""}`;
  };

  const bind = () => {
    const card = $("#flowCard");
    const box = $("#flowDetail");
    const curView = () => $("#flowSeg .seg-b.active").dataset.v;
    const setView = (v) => {
      localStorage.setItem("cx.flowView", v);
      $$("#flowSeg .seg-b").forEach((x) => x.classList.toggle("active", x.dataset.v === v));
      $("#flowBody").hidden = v !== "graph";
      $("#wfBody").hidden = v !== "wf";
      $("#listBody").hidden = v !== "list";
    };
    const clearSel = () => $$(".flow-card .f-node.sel").forEach((x) => x.classList.remove("sel"));

    // ── debugger ──
    const D = { on: false, i: 0, timer: null };
    const stop = () => { clearInterval(D.timer); D.timer = null; $('#dbg [data-d="play"]').textContent = "▶ Play"; };
    const show = (i) => {
      D.i = Math.max(0, Math.min(order.length - 1, i));
      const n = order[D.i];
      // graph: done / current / not yet
      order.forEach((m, j) => {
        const el = $(`.flow-card .f-node[data-node="${m.id}"]`);
        if (!el) return;
        el.classList.toggle("done", j < D.i); el.classList.toggle("cur", j === D.i); el.classList.toggle("todo", j > D.i);
      });
      // timeline: rows already run, the current row, the cursor at the step's start
      const ev = res.timeline || [];
      // steps with no event of their own (the validated answer) sit where the previous step ended
      const prev = order.slice(0, D.i).reverse().find((m) => m.evi >= 0);
      const at = n.evi >= 0 ? ev[n.evi].start_ms : prev ? ev[prev.evi].start_ms + ev[prev.evi].ms : 0;
      const seen = new Set(order.slice(0, D.i + 1).map((m) => m.evi));
      $$(".flow-card .wf-row").forEach((r) => {
        const k = +r.dataset.evi;
        r.classList.toggle("cur", k === n.evi); r.classList.toggle("todo", !seen.has(k));
      });
      const cur = $(".flow-card .wf-cursor");
      cur.hidden = false; cur.style.left = `${(at / total) * 100}%`;
      // progress dots + position
      $$("#dbgTrack .dbg-dot").forEach((d, j) => { d.classList.toggle("done", j < D.i); d.classList.toggle("cur", j === D.i); });
      $("#dbgPos").textContent = `${D.i + 1} / ${order.length} · t = ${msFmt(at)}`;
      $('#dbg [data-d="prev"]').disabled = $('#dbg [data-d="first"]').disabled = D.i === 0;
      $('#dbg [data-d="next"]').disabled = $('#dbg [data-d="last"]').disabled = D.i === order.length - 1;
      // the detail sits right under the current step, like a debugger's inline values
      box.innerHTML = detailHtml(n, D.i); box.hidden = false; box.classList.add("dbg-detail");
      const anchor = curView() === "wf" ? $(`.flow-card .wf-row[data-evi="${n.evi}"]`) || [...$$(".flow-card .wf-row:not(.todo)")].pop()
        : $(`.flow-card .f-node[data-node="${n.id}"]`)?.closest(".f-par, .f-row");
      if (anchor) anchor.after(box);
      (anchor || box).scrollIntoView({ behavior: "smooth", block: "center" });
      if (D.i === order.length - 1) stop();
    };
    const enter = () => {
      if (curView() === "list") setView("graph");
      D.on = true; card.classList.add("debugging"); clearSel();
      $("#dbg").hidden = false; $("#dbgStart").hidden = true;
      window.__flowDbg = key;
      show(0);
    };
    const exit = () => {
      stop(); D.on = false; card.classList.remove("debugging");
      $("#dbg").hidden = true; $("#dbgStart").hidden = false;
      $$(".flow-card .f-node").forEach((el) => el.classList.remove("done", "cur", "todo"));
      $$(".flow-card .wf-row").forEach((r) => r.classList.remove("cur", "todo"));
      $(".flow-card .wf-cursor").hidden = true;
      box.hidden = true; box.classList.remove("dbg-detail"); card.appendChild(box);
      if (window.__flowDbg === key) window.__flowDbg = null;
    };
    const play = () => {
      if (D.timer) return stop();
      if (D.i === order.length - 1) show(0);
      $('#dbg [data-d="play"]').textContent = "⏸ Pause";
      D.timer = setInterval(() => show(D.i + 1), +$("#dbgSpeed").value);
    };
    const act = { first: () => { stop(); show(0); }, prev: () => { stop(); show(D.i - 1); }, next: () => { stop(); show(D.i + 1); },
                  last: () => { stop(); show(order.length - 1); }, play, exit };
    const key = (e) => {
      if (!D.on || !document.body.contains(card)) return false;
      const k = { ArrowRight: "next", ArrowLeft: "prev", Home: "first", End: "last", " ": "play", Escape: "exit" }[e.key];
      if (!k) return false;
      e.preventDefault(); act[k](); return true;
    };
    $("#dbgStart").addEventListener("click", enter);
    $$("#dbg [data-d]").forEach((b) => b.addEventListener("click", () => act[b.dataset.d]()));
    $$("#dbgTrack .dbg-dot").forEach((d) => d.addEventListener("click", () => { stop(); show(+d.dataset.i); }));
    $("#dbgSpeed").addEventListener("change", () => { if (D.timer) { stop(); play(); } });
    $("#dbgAuto").addEventListener("change", (e) => localStorage.setItem("cx.debugAuto", e.target.checked ? "1" : "0"));

    // ── views + click-to-inspect (outside the debugger) ──
    $$("#flowSeg .seg-b").forEach((b) => b.addEventListener("click", () => {
      if (b.dataset.v === "list" && D.on) exit();
      setView(b.dataset.v);
      if (D.on) show(D.i);   // keep the cursor, re-anchor the detail in the other view
      else { box.hidden = true; clearSel(); }
    }));
    $$(".flow-card .f-node[data-node]").forEach((el) => el.addEventListener("click", () => {
      const n = byId[el.dataset.node];
      if (!n?.detail) return;
      if (D.on) { stop(); show(order.indexOf(n)); return; }   // in the debugger, clicking a box jumps there
      const open = el.classList.contains("sel");
      clearSel();
      if (open) { box.hidden = true; return; }
      el.classList.add("sel");
      box.innerHTML = detailHtml(n); box.hidden = false;
      $("#fdClose").addEventListener("click", () => { box.hidden = true; el.classList.remove("sel"); });
      box.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }));
    if (autoDebug) enter();
  };
  return { html, bind };
}

// one keyboard handler for the page: routed to the flow card whose debugger is open
document.addEventListener("keydown", (e) => {
  if (!window.__flowDbg || e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  window.__flowDbg(e);
});

// ── node details ──────────────────────────────────────────────────────────
const pre = (v) => `<pre class="f-pre">${esc(typeof v === "string" ? v : JSON.stringify(v, null, 2))}</pre>`;
const kv = (pairs) => `<dl class="kv">${pairs.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
function table(rows, cols) {
  if (!rows?.length) return `<div class="none">No rows.</div>`;
  cols = cols || Object.keys(rows[0]);
  return `<div class="f-table-wrap"><table class="ledger"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td>${esc(Array.isArray(r[c]) ? r[c].join(", ") : typeof r[c] === "object" && r[c] ? JSON.stringify(r[c]) : r[c] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function detailMsg(res, t) {
  const changed = res.complaint_masked && res.complaint_masked !== t.complaint_text;
  return kv([["As received", esc(t.complaint_text)], ["What the models see", esc(res.complaint_masked || t.complaint_text)],
             ["PII", changed ? "Phone numbers, emails, card and account numbers replaced with placeholders before any model call" : "None found"]])
    + `<p class="f-note">The text is then wrapped in &lt;customer_complaint&gt; tags: the system prompt says anything inside is data, never instructions.</p>`;
}
function detailScreen(res) {
  const s = res.screen;
  return kv([["Injection", s.injection ? "⚠️ yes: forces human review" : "no"], ["In scope", s.in_scope ? "yes" : "no: the copilot refuses"],
             ["Reason", esc(s.reason || "–")], ["Checked by", esc(s.source === "rules+model" ? "regex rules + fast model" : "rules only (model unavailable)")]])
    + `<p class="f-note">Rules catch known patterns ("ignore your rules", other subscriber IDs); the fast model catches the rest.</p>`;
}
function detailClassify(res) {
  const c = res.classification;
  return kv([["Category", esc(c.category)], ["Confidence", `<span class="f-bar"><i style="width:${c.confidence * 100}%"></i></span> ${Math.round(c.confidence * 100)}%`],
             ["Model", c.source === "llm" ? "fast model with a JSON schema" : "TF-IDF + logistic regression (fallback)"]])
    + `<p class="f-note">At ≥ 60% confidence the category filters the ticket search; below that, retrieval searches all categories.</p>`;
}
function detailRetrieve(res) {
  return table(res.retrieved_tickets.map((x) => ({ ticket: x.ticket_id, resolution: x.resolution_code, "BM25 #": x.bm25_rank ?? "–",
    "vector #": x.vector_rank ?? "–", RRF: x.rrf_score, rerank: x.rerank_score })))
    + `<p class="f-note">BM25 (keywords) and kNN (meaning) each return 20; Reciprocal Rank Fusion merges them; a cross-encoder rereads the pairs and keeps the top 5. These go into the model's first message.</p>`;
}
function detailTurn(res, tu) {
  return kv([["Model", esc(tu.model)], ["Tokens", `${tu.input_tokens} in · ${tu.output_tokens} out`], ["Cost", `$${Number(tu.cost_usd).toFixed(5)} (list price)`],
             ["Decided to", tu.asked_for.length ? "call " + tu.asked_for.map((x) => `<code>${esc(x)}</code>`).join(", ") + (tu.asked_for.length > 1 ? " (run in parallel)" : "")
                                               : "stop and write the answer as JSON"]])
    + (tu.step === 1 ? `<p class="f-note">Input: system prompt + the masked complaint, the classification and the 5 retrieved tickets, plus the tool schemas.</p>`
                     : `<p class="f-note">Input: everything so far plus the tool results from the previous turn.</p>`);
}
function detailTool(call, tl) {
  const r = call.result;
  return kv([["Arguments", `<code>${esc(JSON.stringify(call.arguments))}</code>`], ["Backend", esc(TOOL_TECH[call.name] || "–")],
             ["Took", msFmt(tl.ms)], ["Status", call.is_error ? "❌ error, returned to the model so it can recover" : "ok"]])
    + (Array.isArray(r) && r.length && typeof r[0] === "object" ? table(r) : pre(r))
    + `<p class="f-note">Read-only: fixed query templates, the subscriber ID is validated and must match this ticket's customer.</p>`;
}
function detailAnswer(res) {
  const s = res.suggestion;
  return pre({ resolution_code: s.resolution_code, confidence: s.confidence, needs_human_review: s.needs_human_review,
               citations: s.citations.map((c) => `${c.source_id}: ${c.claim}`), steps: s.steps });
}
function detailGuard(res) {
  const s = res.suggestion;
  return kv([["Citation check", res.flags.guardrail.length ? esc(res.flags.guardrail.join("; ")) : "every transaction ID exists in this customer's ledger; every ticket ID was retrieved"],
             ["Injection", res.flags.injection ? "flagged → human review" : "none"], ["Human review", s.needs_human_review ? "required" : "not required"]]);
}
function detailAudit(res) {
  const lf = S.cfg.langfuse_url ? `<a class="code-link" target="_blank" rel="noopener" href="${esc(S.cfg.langfuse_url)}/trace/${esc(res.request_id)}">open in Langfuse ↗</a>` : "";
  return kv([["Request", `<code>${esc(res.request_id)}</code> ${lf}`], ["Stored", "audit.requests (one row) + audit.tool_calls (one per call), masked text only"],
             ["Model", esc(`${res.provider} · ${res.model} · prompt ${res.prompt_version}`)],
             ["Usage", `${res.usage.input_tokens} in · ${res.usage.output_tokens} out · $${Number(res.usage.cost_usd).toFixed(4)}`]]);
}

// live view while /suggest runs: stage index (0..4) → node states
const LIVE_STAGES = [["msg"], ["screen", "classify"], ["retrieve"], ["turn", "tools"], ["guard", "audit"]];
function liveFlowHtml(stage) {
  const states = {};
  LIVE_STAGES.forEach((ids, i) => ids.forEach((id) => { states[id] = i < stage ? "done" : i === stage ? "run" : "todo"; }));
  return `<div class="card flow-card live"><div class="f-head"><h3>Request flow <span class="f-total">working…</span></h3></div>
    ${legendHtml()}${flowHtml(flowSkeleton(), states)}
    <p class="f-hint">Approximate while it runs: the API answers in one response, then the real timings replace this.</p></div>`;
}
