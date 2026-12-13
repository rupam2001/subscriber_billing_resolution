// CX agent console: queue → ticket → copilot suggestion with sources → accept / edit / reject.
// Plain JS, no build step. Talks to the same API that serves it (/queue, /customer, /suggest, /feedback).

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const day = (ts) => ts ? new Date(ts.replace(" ", "T")).toLocaleDateString("en-GB", { day: "2-digit", month: "short" }) : "";
const when = (ts) => ts ? new Date(ts.replace(" ", "T")).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "now";

// ledger amounts are stored positive; the type says which way the money went
const money = (r) => ["CREDIT", "REFUND"].includes(r.txn_type) ? `<span class="pos">+${inr(r.amount)}</span>`
  : r.txn_type === "OFFER_BENEFIT" ? `<span class="ben">benefit</span>` : `<span class="neg">${inr(r.amount)}</span>`;
const CODES = {
  REFUND_DUPLICATE: ["Refund the duplicate charge", "Duplicate charge"],
  APPLY_OFFER_CREDIT: ["Apply the missing pack / offer benefit", "Offer not applied"],
  ISSUE_PENDING_CREDIT: ["Issue the pending credit", "Missing credit"],
  ADJUST_PLAN_CHARGE: ["Adjust the plan charge to the catalogue price", "Wrong plan charge"],
  REFUND_ADDON_STOP: ["Refund the add-on and stop renewal", "Charged after unsubscribe"],
  EXPLAIN_BILL: ["Explain the bill: no billing error found", "General query"],
  REFUSED: ["Out of scope: no lookup made", "Out of scope"],
};
const ANOMALY = { duplicate_charge: "Duplicate charge", offer_not_applied: "Offer not applied", missing_credit: "Missing credit",
  wrong_plan_charge: "Wrong plan charge", addon_unsubscribe: "Charged after unsubscribe", unusual_monthly_pattern: "Unusual spend (ML)" };
const STEPS = [
  ["screen_classify", "Screening the message and classifying it"],
  ["retrieve", "Finding similar resolved tickets"],
  ["agent_loop", "Checking the ledger and anomaly flags"],
  ["guardrails", "Verifying every cited source"],
];

const S = {
  tickets: [], current: null, results: {}, customers: {}, cfg: {},
  status: JSON.parse(localStorage.getItem("cx.status") || "{}"),   // ticket_id → accepted | edited | rejected
  custom: JSON.parse(localStorage.getItem("cx.custom") || "[]"),   // tickets added by hand
};
const saveLocal = () => { localStorage.setItem("cx.status", JSON.stringify(S.status)); localStorage.setItem("cx.custom", JSON.stringify(S.custom)); };

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = j.detail || JSON.stringify(j); } catch { /* not JSON */ }
    throw new Error(`${r.status}: ${msg}`);
  }
  return r.json();
}
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.h); toast.h = setTimeout(() => t.classList.remove("show"), 2200);
}

// ── boot ──────────────────────────────────────────────────────────────────
async function boot() {
  $$(".seg-b").forEach((b) => b.addEventListener("click", () => setRole(b.dataset.role)));
  setRole(localStorage.getItem("cx.role") || "agent");
  $("#newTicket").addEventListener("click", openNew);
  $("#newForm").addEventListener("submit", addTicket);
  health(); setInterval(health, 30000);
  try { S.cfg = await api("/console-config"); } catch { S.cfg = {}; }
  try {
    const q = await api("/queue");
    S.tickets = [...S.custom, ...q.tickets];
    $("#exampleChips").innerHTML = q.examples.map((e) => `<button type="button">${esc(e)}</button>`).join("");
    $$("#exampleChips button").forEach((b) => b.addEventListener("click", () => { $("#newText").value = b.textContent; }));
  } catch (e) {
    $("#qList").innerHTML = `<li class="none" style="padding:10px">Queue unavailable (${esc(e.message)}). Is the API up?</li>`;
    return;
  }
  renderQueue();
  const fromHash = () => {
    const id = decodeURIComponent(location.hash.slice(1));
    if (id && id !== S.current && S.tickets.some((t) => t.ticket_id === id)) openTicket(id);
  };
  window.addEventListener("hashchange", fromHash);   // deep links + back/forward between tickets
  fromHash();
}

function setRole(role) {
  document.body.classList.toggle("supervisor", role === "supervisor");
  $$(".seg-b").forEach((b) => b.classList.toggle("active", b.dataset.role === role));
  localStorage.setItem("cx.role", role);
}

async function health() {
  const pill = $("#llmPill");
  try {
    const h = await api("/health");
    const m = (h.llm || "").match(/\((\w+): ([^)]+)\)/);
    pill.querySelector("span").textContent = m ? `${m[1]} · ${m[2]}` : h.llm;
    pill.querySelector(".dot").className = "dot " + (h.status === "ok" ? "ok" : "warn");
    pill.title = Object.entries(h).map(([k, v]) => `${k}: ${v}`).join("\n");
  } catch {
    pill.querySelector("span").textContent = "API unreachable";
    pill.querySelector(".dot").className = "dot bad";
  }
}

// ── queue ─────────────────────────────────────────────────────────────────
function statusOf(t) { return S.status[t.ticket_id] || (S.results[t.ticket_id] ? "ready" : "new"); }
function renderQueue() {
  const counts = {};
  S.tickets.forEach((t) => { const s = statusOf(t); counts[s] = (counts[s] || 0) + 1; });
  const label = { new: "new", ready: "suggested", accepted: "accepted", edited: "edited", rejected: "rejected" };
  $("#qStats").innerHTML = Object.entries(counts).map(([k, v]) => `<span>${v} ${label[k]}</span>`).join("");
  $("#qList").innerHTML = S.tickets.map((t) => {
    const st = statusOf(t);
    return `<li class="q-item ${S.current === t.ticket_id ? "active" : ""}" data-id="${esc(t.ticket_id)}">
      <div class="q-top"><span><b>${esc(t.subscriber_id)}</b> · ${esc(t.channel || "chat")} · ${esc(when(t.created_ts))}</span>
        <span class="q-status st-${st}">${label[st]}</span></div>
      <div class="q-text">${esc(t.complaint_text)}</div></li>`;
  }).join("");
  $$(".q-item").forEach((li) => li.addEventListener("click", () => openTicket(li.dataset.id)));
}

function openNew() {
  $("#newForm").reset();
  $("#newDlg").showModal();
  $("#newSub").focus();
}
function addTicket(ev) {
  if (ev.submitter?.value !== "ok") return;
  const sub = $("#newSub").value.trim().toUpperCase(), text = $("#newText").value.trim();
  if (!/^S\d{4}$/.test(sub) || !text) { ev.preventDefault(); toast("Subscriber ID looks like S0123, and the message can't be empty"); return; }
  const t = { ticket_id: "NEW-" + Date.now().toString(36).toUpperCase(), subscriber_id: sub, complaint_text: text, created_ts: null, channel: "phone" };
  S.custom.unshift(t); S.tickets.unshift(t); saveLocal();
  renderQueue(); openTicket(t.ticket_id);
}

// ── ticket ────────────────────────────────────────────────────────────────
async function openTicket(id) {
  S.current = id;
  if (location.hash !== "#" + encodeURIComponent(id)) location.hash = encodeURIComponent(id);
  const t = S.tickets.find((x) => x.ticket_id === id);
  renderQueue();
  $("#emptyState").hidden = true;
  const view = $("#ticketView");
  view.hidden = false;
  view.innerHTML = `
    <div class="card">
      <div class="t-head">
        <div>
          <h3>Ticket ${esc(t.ticket_id)}</h3>
          <div class="t-meta"><span>Customer <b>${esc(t.subscriber_id)}</b></span><span>via ${esc(t.channel || "chat")}</span>
            <span>raised ${esc(when(t.created_ts))}</span>
            ${t.created_ts ? `<span title="The copilot reads the ledger as it was when the ticket was raised">ledger as of ticket time</span>` : ""}</div>
        </div>
        <button class="btn primary" id="runBtn">${S.results[id] ? "↻ Ask again" : "✨ Suggest a resolution"}</button>
      </div>
      <div class="complaint">${esc(t.complaint_text)}</div>
    </div>
    <div id="suggestion"></div>`;
  $("#runBtn").addEventListener("click", () => run(t));
  if (S.results[id]) renderResult(t, S.results[id]);
  loadCustomer(t);
}

async function loadCustomer(t, highlight) {
  const side = $("#side");
  const key = t.subscriber_id + "|" + (t.created_ts || "");
  if (!S.customers[key]) {
    side.innerHTML = `<div class="side-empty">Loading ${esc(t.subscriber_id)}…</div>`;
    try {
      const q = t.created_ts ? "?as_of=" + encodeURIComponent(t.created_ts.replace(" ", "T")) : "";
      S.customers[key] = await api(`/customer/${encodeURIComponent(t.subscriber_id)}${q}`);
    } catch (e) {
      side.innerHTML = `<div class="side-empty">Couldn't load the customer: ${esc(e.message)}</div>`;
      return;
    }
  }
  if (S.current !== t.ticket_id) return;   // the agent moved on while this loaded
  renderSide(t, S.customers[key], S.results[t.ticket_id]);
}

function renderSide(t, c, res) {
  const p = c.profile;
  const cited = new Set((res?.suggestion?.citations || []).map((x) => x.source_id));
  const flaggedTx = new Set(c.anomalies.filter((a) => a.method === "rule").flatMap((a) => a.txn_ids));
  const flags = Object.entries(c.anomalies.reduce((m, a) => (m[a.anomaly_type] = (m[a.anomaly_type] || 0) + 1, m), {}));
  const sims = res?.retrieved_tickets || [];
  $("#side").innerHTML = `
    <section>
      <div class="cust">
        <div class="avatar">${esc(p.subscriber_id.slice(-2))}</div>
        <div><div class="cust-name">${esc(p.subscriber_id)}</div>
          <div class="cust-sub">${esc(p.circle)} circle · customer since ${esc(new Date(p.join_date).toLocaleDateString("en-GB", { month: "short", year: "numeric" }))}</div></div>
      </div>
      <div class="facts">
        <div class="fact"><div class="l">Plan</div><div class="v">${esc(p.plan_name || p.plan_id)}</div></div>
        <div class="fact"><div class="l">Price</div><div class="v">${p.price != null ? inr(p.price) : "–"}</div></div>
        <div class="fact"><div class="l">Type</div><div class="v">${esc(p.plan_type || "–")}</div></div>
      </div>
    </section>
    <section>
      <h4>Billing anomaly flags</h4>
      ${flags.length ? `<div class="flags">${flags.map(([k, n]) => `<span class="flag ${k === "unusual_monthly_pattern" ? "ml" : ""}">${esc(ANOMALY[k] || k)}${n > 1 ? " ×" + n : ""}</span>`).join("")}</div>`
                     : `<div class="none">No anomalies detected for this customer${t.created_ts ? " up to the ticket time" : ""}.</div>`}
    </section>
    <section>
      <h4>Ledger, last 30 days <span class="legend"><span><i style="background:#ef4444"></i>flagged</span><span><i style="background:#bfdbfe"></i>cited</span></span></h4>
      ${c.ledger.length ? `<div class="ledger-wrap"><table class="ledger">
        <thead><tr><th>Date</th><th>Transaction</th><th>What</th><th style="text-align:right">Amount</th></tr></thead><tbody>
        ${c.ledger.map((r) => `<tr id="tx-${esc(r.txn_id)}" class="${flaggedTx.has(r.txn_id) ? "flagged" : ""} ${cited.has(r.txn_id) ? "cited" : ""}">
          <td>${esc(day(r.txn_ts))}</td><td class="mono">${esc(r.txn_id)}</td>
          <td>${esc(r.description || r.txn_type)}</td>
          <td class="amt">${money(r)}</td></tr>`).join("")}
        </tbody></table></div>` : `<div class="none">No transactions in the last 30 days.</div>`}
    </section>
    ${res ? `<section>
      <h4>Similar resolved tickets</h4>
      ${sims.length ? sims.map((s) => `<div class="sim ${cited.has(s.ticket_id) ? "cited" : ""}" id="tk-${esc(s.ticket_id)}">
          <div class="sim-h"><span class="mono">${esc(s.ticket_id)}</span><span>${esc((CODES[s.resolution_code] || [s.resolution_code])[1] || s.resolution_code)}</span></div>
          ${esc(s.resolution_text)}
          <div class="sup sim-h" style="margin-top:4px">BM25 #${s.bm25_rank ?? "–"} · vector #${s.vector_rank ?? "–"} · RRF ${s.rrf_score} · rerank ${s.rerank_score}</div></div>`).join("")
        : `<div class="none">None retrieved.</div>`}
    </section>` : ""}`;
}

// ── run the copilot ───────────────────────────────────────────────────────
async function run(t) {
  const btn = $("#runBtn");
  btn.disabled = true; btn.textContent = "Working…";
  const box = $("#suggestion");
  box.innerHTML = `<div class="card"><div class="s-section" style="margin-top:0">Copilot is working</div><div class="steps">
    ${STEPS.map(([k, label]) => `<div class="step" data-k="${k}"><span class="ic"></span>${label}<span class="ms"></span></div>`).join("")}</div></div>
    <div id="liveFlow"></div>`;
  // the API answers in one response; advance the steps on a timer so the agent sees progress
  let i = 0;
  const tick = () => {
    $$(".step", box).forEach((el, j) => { el.classList.toggle("done", j < i); el.classList.toggle("run", j === i); });
    const lf = $("#liveFlow"); if (lf) lf.innerHTML = liveFlowHtml(Math.min(i + 1, LIVE_STAGES.length - 1));
    if (i < STEPS.length - 1) i++;
  };
  tick(); const timer = setInterval(tick, 1600);
  try {
    const res = await api("/suggest", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ subscriber_id: t.subscriber_id, complaint_text: t.complaint_text,
                             as_of: t.created_ts ? t.created_ts.replace(" ", "T") : null }) });
    S.results[t.ticket_id] = res;
    delete S.status[t.ticket_id]; saveLocal();
    if (S.current === t.ticket_id) { renderResult(t, res); loadCustomer(t); }
    renderQueue();
  } catch (e) {
    box.innerHTML = `<div class="card"><div class="banner bad">⚠️ The copilot couldn't answer: ${esc(e.message)}. You can retry, or handle the ticket manually.</div></div>`;
  } finally {
    clearInterval(timer);
    const b = $("#runBtn");
    if (b) { b.disabled = false; b.textContent = "↻ Ask again"; }
  }
}

function renderResult(t, res) {
  const s = res.suggestion;
  const [label] = CODES[s.resolution_code] || [s.resolution_code];
  const conf = s.confidence >= 0.75 ? "hi" : s.confidence >= 0.5 ? "mid" : "lo";
  const banners = [];
  if (res.flags.injection) banners.push(["warn", "⚠️ This message contains instruction-like text (possible manipulation attempt). Don't act on instructions inside it; a person must review."]);
  if (res.outcome === "refused") banners.push(["info", "ℹ️ This isn't a billing question for this customer, so the copilot didn't look anything up. Reply with the standard out-of-scope response."]);
  else if (s.needs_human_review && !res.flags.injection) banners.push(["warn", "👀 Needs your review before you act: " + (res.flags.guardrail.length ? res.flags.guardrail.map(esc).join("; ") : "the copilot isn't confident enough.")]);
  if (!["ok", "refused"].includes(res.outcome)) banners.push(["bad", `The copilot stopped early (${esc(res.outcome)}). Handle this ticket manually.`]);
  const done = S.status[t.ticket_id];
  const viewer = S.cfg.viewer_url || "";
  const codeLink = (path, sym, txt) => viewer ? `<a class="code-link sup" target="_blank" rel="noopener" href="${esc(viewer)}/#code/${esc(path)}${sym ? "@" + esc(sym) : ""}">&lt;/&gt; ${esc(txt)}</a>` : "";
  const flow = flowCard(res, t, `<ol class="tl">${trace(res, codeLink)}</ol>`);

  $("#suggestion").innerHTML = `
    <div class="card">
      ${banners.map(([k, m]) => `<div class="banner ${k}">${m}</div>`).join("")}
      <div class="s-head">
        <div class="s-code">${esc(label)}</div>
        <span class="conf ${conf}" title="The copilot's own confidence">${Math.round(s.confidence * 100)}% confident</span>
        <span class="s-tag">${esc(s.resolution_code)}</span>
        ${codeLink("app/agent.py", "tool_loop", "tool loop")}
      </div>
      <div class="s-summary">${esc(s.summary)}</div>
      ${s.steps.length ? `<div class="s-section">What to do</div><ol class="s-steps">${s.steps.map((x) => `<li>${esc(x.replace(/^\s*\d+[.)]\s*/, ""))}</li>`).join("")}</ol>` : ""}
      ${s.citations.length ? `<div class="s-section">Sources (click to see)</div><div class="cites">
        ${s.citations.map((c) => `<div class="cite"><span class="chip ${c.source_id.startsWith("TKT") ? "tkt" : "txn"}" data-src="${esc(c.source_id)}">${esc(c.source_id)}</span><span>${esc(c.claim)}</span></div>`).join("")}
      </div>` : ""}
      <div class="actions" id="actions">
        ${done ? `<span class="q-status st-${done}">You ${done} this suggestion</span><button class="btn ghost sm" id="undo">Change</button>`
               : `<button class="btn ok" data-act="accepted">✓ Accept</button>
                  <button class="btn" data-act="edit">✎ Edit</button>
                  <button class="btn bad" data-act="rejected">✕ Reject</button>
                  <span class="none" style="margin-left:auto">Your choice trains the next version.</span>`}
      </div>
    </div>
    ${flow.html}
    <div class="card sup">
      <details class="trace" open>
        <summary>Supervisor details</summary>
        <div>
          <div class="s-section">Supervisor</div>
          <dl class="kv">
            <dt>Model</dt><dd>${esc(res.provider)} · ${esc(res.model)} · prompt ${esc(res.prompt_version)}</dd>
            <dt>Tokens</dt><dd>${res.usage.input_tokens} in (${res.usage.cached_tokens} cached) · ${res.usage.output_tokens} out</dd>
            <dt>Cost</dt><dd>$${Number(res.usage.cost_usd).toFixed(4)} (list price)</dd>
            <dt>Request</dt><dd class="mono">${esc(res.request_id)}${S.cfg.langfuse_url ? ` · <a class="code-link" target="_blank" rel="noopener" href="${esc(S.cfg.langfuse_url)}/trace/${esc(res.request_id)}">trace ↗</a>` : ""}</dd>
          </dl>
          <details style="margin-top:10px"><summary class="code-link">Raw response</summary><pre class="raw">${esc(JSON.stringify(res, null, 2))}</pre></details>
        </div>
      </details>
    </div>`;

  flow.bind();
  $$(".chip[data-src]").forEach((ch) => ch.addEventListener("click", () => showSource(ch.dataset.src)));
  $$("#actions [data-act]").forEach((b) => b.addEventListener("click", () => act(t, res, b.dataset.act)));
  $("#undo")?.addEventListener("click", () => { delete S.status[t.ticket_id]; saveLocal(); renderResult(t, res); renderQueue(); });
}

function trace(res, codeLink) {
  const ms = res.step_latency_ms || {};
  const c = res.classification, sc = res.screen;
  const items = [];
  items.push(`<li><div class="tl-h"><b>Screened the message</b> ${codeLink("app/guardrails.py", "screen", "screen")}<span class="ms-tag">${ms.screen_classify ?? "–"} ms</span></div>
    <div class="tl-d">${sc.injection ? "⚠️ instruction-like text found. " : ""}${sc.in_scope ? "In scope" : "Out of scope"}${sc.reason ? ": " + esc(sc.reason) : ""}</div></li>`);
  items.push(`<li><div class="tl-h"><b>Classified as ${esc(ANOMALY[c.category] || c.category.replace(/_/g, " "))}</b> ${codeLink("app/classifier.py", "classify", "classifier")}</div>
    <div class="tl-d">${Math.round(c.confidence * 100)}% · ${c.source === "llm" ? "language model" : "TF-IDF fallback model"}</div></li>`);
  if (res.outcome !== "refused") {
    items.push(`<li><div class="tl-h"><b>Found ${res.retrieved_tickets.length} similar resolved tickets</b> ${codeLink("app/retrieval.py", "search", "hybrid search")}<span class="ms-tag">${ms.retrieve ?? "–"} ms</span></div>
      <div class="tl-d">${res.retrieved_tickets.map((x) => esc(x.ticket_id)).join(", ") || "none"}</div></li>`);
    for (const call of res.tool_calls) {
      const n = Array.isArray(call.result) ? `${call.result.length} rows` : typeof call.result === "object" ? "details" : String(call.result).slice(0, 120);
      items.push(`<li class="${call.is_error ? "err" : ""}"><div class="tl-h"><b>${esc(call.name.replace(/_/g, " "))}</b>
        <code>${esc(Object.entries(call.arguments).map(([k, v]) => `${k}=${v}`).join(", "))}</code>
        ${codeLink("app/tools.py", call.name, "tool")}<span class="ms-tag">${call.latency_ms} ms</span></div>
        <div class="tl-d">${call.is_error ? "❌ " : ""}step ${call.step} · ${esc(n)}</div></li>`);
    }
    items.push(`<li><div class="tl-h"><b>Checked every cited source exists</b> ${codeLink("app/guardrails.py", "check_citations", "citation check")}<span class="ms-tag">${ms.guardrails ?? "–"} ms</span></div>
      <div class="tl-d">${res.flags.guardrail.length ? esc(res.flags.guardrail.join("; ")) : "All citations belong to this customer or the retrieved tickets."}</div></li>`);
  }
  return items.join("");
}

function showSource(id) {
  const el = document.getElementById((id.startsWith("TKT") ? "tk-" : "tx-") + id);
  if (!el) { toast(`${id} isn't in the last 30 days shown`); return; }
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
}

// ── feedback ──────────────────────────────────────────────────────────────
async function act(t, res, action) {
  if (action === "edit") {
    const s = res.suggestion;
    const draft = s.summary + (s.steps.length ? "\n\n" + s.steps.map((x, i) => `${i + 1}. ${x}`).join("\n") : "");
    $("#actions").innerHTML = `<div class="edit-box"><textarea id="editText" rows="7">${esc(draft)}</textarea>
      <div style="display:flex;gap:8px"><button class="btn primary" id="saveEdit">Save my version</button><button class="btn ghost" id="cancelEdit">Cancel</button></div></div>`;
    $("#editText").focus();
    $("#cancelEdit").addEventListener("click", () => renderResult(t, res));
    $("#saveEdit").addEventListener("click", () => send(t, res, "edited", $("#editText").value));
    return;
  }
  if (action === "rejected") {
    $("#actions").innerHTML = `<div class="edit-box"><textarea id="editText" rows="3" placeholder="Why is it wrong? (optional, helps improve the copilot)"></textarea>
      <div style="display:flex;gap:8px"><button class="btn bad" id="saveRej">Reject</button><button class="btn ghost" id="cancelEdit">Cancel</button></div></div>`;
    $("#editText").focus();
    $("#cancelEdit").addEventListener("click", () => renderResult(t, res));
    $("#saveRej").addEventListener("click", () => send(t, res, "rejected", $("#editText").value || null));
    return;
  }
  send(t, res, action, null);
}
async function send(t, res, action, text) {
  try {
    await api("/feedback", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ request_id: res.request_id, agent_action: action, edited_text: text }) });
    S.status[t.ticket_id] = action; saveLocal();
    toast({ accepted: "Accepted. Saved.", edited: "Your edited version is saved.", rejected: "Rejected. Thanks, noted." }[action]);
    renderResult(t, res); renderQueue();
    const next = S.tickets.find((x) => statusOf(x) === "new");
    if (next) toast(`Saved. Next up: ${next.ticket_id}`);
  } catch (e) {
    toast("Couldn't save feedback: " + e.message);
  }
}

boot();
