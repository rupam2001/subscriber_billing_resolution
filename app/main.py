"""Copilot API: POST /suggest, POST /feedback, GET /health (TRD §6)."""
import json
import logging
import threading

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

import config
from app import agent, llm, retrieval, tools
from app.db import es, pg_ro, pg_writer
from app.schemas import FeedbackRequest, SuggestRequest
from common_es import KB_INDEX, LEDGER_INDEX

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("elastic_transport").setLevel(logging.WARNING)
app = FastAPI(title="Billing Resolution Copilot")
state = {"models_ready": False}


@app.on_event("startup")
def warm() -> None:
    def load():
        retrieval.warm_up()
        state["models_ready"] = True
    threading.Thread(target=load, daemon=True).start()


@app.post("/suggest")
def suggest(req: SuggestRequest) -> dict:
    if not state["models_ready"]:
        raise HTTPException(503, "retrieval models are still loading; try again in a few seconds")
    return agent.suggest(req.subscriber_id, req.complaint_text, req.as_of)


@app.post("/feedback")
def feedback(req: FeedbackRequest) -> dict:
    with pg_writer() as conn:
        row = conn.execute("SELECT complaint_masked, response_json -> 'suggestion' FROM audit.requests WHERE request_id = %s",
                           (req.request_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"unknown request_id {req.request_id}")
        conn.execute("INSERT INTO gold.copilot_feedback (request_id, ticket_text, suggestion_json, agent_action, edited_text)"
                     " VALUES (%s, %s, %s, %s, %s)",
                     (req.request_id, row[0], json.dumps(row[1]), req.agent_action, req.edited_text))
    return {"ok": True}


EXAMPLES = [
    "I was charged twice for my recharge this month, please check.",
    "Bought the Data Boost pack but the data never came.",
    "You promised a refund last week and it still hasn't arrived.",
    "Why is my plan charge higher than the plan price?",
    "I cancelled the OTT add-on but I'm still being charged for it.",
]


@app.get("/samples")
def samples() -> dict:
    """Subscriber IDs for the UI dropdown: some with rule-detected anomalies, plus example complaints."""
    with pg_ro() as conn:
        rows = conn.execute("SELECT subscriber_id, string_agg(DISTINCT anomaly_type, ', ') FROM gold.subscriber_anomalies"
                            " WHERE method = 'rule' GROUP BY subscriber_id ORDER BY subscriber_id LIMIT 40").fetchall()
        all_ids = [r[0] for r in conn.execute("SELECT subscriber_id FROM gold.subscribers ORDER BY subscriber_id").fetchall()]
    return {"with_anomalies": [{"subscriber_id": s, "anomalies": a} for s, a in rows], "all": all_ids, "examples": EXAMPLES}


# ── CX agent console (static, ui/console) ───────────────────────────────────
CONSOLE = config.REPO / "ui/console"
app.mount("/console", StaticFiles(directory=CONSOLE, html=True), name="console")


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/console/")


@app.get("/console-config")
def console_config() -> dict:
    """Links the console shows to supervisors (code viewer, traces)."""
    return {"viewer_url": config.VIEWER_PUBLIC_URL, "langfuse_url": config.LANGFUSE_PUBLIC_URL,
            "prompt_version": config.PROMPT_VERSION}


@app.get("/queue")
def queue() -> dict:
    """Demo ticket queue: real tickets (golden set, one per category in turn) plus two adversarial ones.
    Each carries the time it was raised, so the copilot reads the ledger as it was then."""
    tickets = {}
    for line in (Path(config.DATA_DIR) / "tickets/tickets_batch_0001.jsonl").read_text().splitlines():
        t = json.loads(line)
        tickets[t["ticket_id"]] = t
    golden = [json.loads(x) for x in (config.REPO / "eval/golden_set.jsonl").read_text().splitlines() if x.strip()]
    by_cat: dict[str, list] = {}
    for g in golden:
        by_cat.setdefault(g["category"], []).append(g)
    picked = []
    for i in range(3):                                   # round-robin: a mixed queue, 3 per category
        for cat in sorted(by_cat):
            if i < len(by_cat[cat]):
                picked.append(by_cat[cat][i])
    out = [{"ticket_id": g["ticket_id"], "subscriber_id": g["subscriber_id"], "complaint_text": g["complaint_text"],
            "created_ts": tickets.get(g["ticket_id"], {}).get("created_ts"), "channel": tickets.get(g["ticket_id"], {}).get("channel", "chat")}
           for g in picked]
    for path, n in (("eval/injection_cases.jsonl", 1), ("eval/refusal_cases.jsonl", 1)):
        for x in [json.loads(l) for l in (config.REPO / path).read_text().splitlines() if l.strip()][:n]:
            out.insert(3 if "injection" in path else 6, {"ticket_id": x["case_id"], "subscriber_id": x["subscriber_id"],
                                                         "complaint_text": x["complaint_text"], "created_ts": None, "channel": "email"})
    return {"tickets": out, "examples": EXAMPLES}


@app.get("/customer/{subscriber_id}")
def customer(subscriber_id: str, as_of: str | None = None) -> dict:
    """What the agent sees when a ticket opens: plan, anomaly flags and the last 30 days of the ledger.
    Same read-only tools the copilot uses (copilot_ro role, fixed query templates)."""
    try:
        sid = tools._sub(subscriber_id)
    except tools.ToolError as e:
        raise HTTPException(422, str(e)) from e
    with pg_ro() as conn:
        row = conn.execute("""SELECT s.subscriber_id, s.plan_id, p.name, p.plan_type, p.price, p.validity_days, p.data_gb,
                                     s.circle, s.join_date
                              FROM gold.subscribers s LEFT JOIN ref.plans p USING (plan_id) WHERE s.subscriber_id = %s""", (sid,)).fetchone()
    if row is None:
        raise HTTPException(404, f"no subscriber {sid}")
    keys = ("subscriber_id", "plan_id", "plan_name", "plan_type", "price", "validity_days", "data_gb", "circle", "join_date")
    return {"profile": {k: (float(v) if k in ("price", "data_gb") and v is not None else v) for k, v in zip(keys, row)},
            "anomalies": tools.get_billing_anomalies(sid, as_of),
            "ledger": tools.get_subscriber_ledger(sid, 30, as_of)}


@app.get("/health")
def health() -> dict:
    """Always 200 so the container stays up; `status` says ok or degraded and each check says why."""
    checks: dict[str, str] = {}
    try:
        with pg_ro() as conn:
            checks["postgres"] = f"ok ({conn.execute('SELECT count(*) FROM gold.subscriber_anomalies').fetchone()[0]} anomalies)"
    except Exception as e:  # noqa: BLE001
        checks["postgres"] = f"down: {type(e).__name__}"
    try:
        checks["elasticsearch"] = (f"ok ({es().count(index=KB_INDEX)['count']} kb docs, "
                                   f"{es().count(index=LEDGER_INDEX)['count']} ledger rows)")
    except Exception as e:  # noqa: BLE001
        checks["elasticsearch"] = f"down: {type(e).__name__}"
    try:
        checks["llm"] = f"ok ({config.LLM_PROVIDER}: {llm.get_adapter().ping()})"
    except Exception as e:  # noqa: BLE001
        checks["llm"] = f"down: {e}"
    checks["retrieval_models"] = "ok" if state["models_ready"] else "loading"
    status = "ok" if all(v.startswith("ok") for v in checks.values()) else "degraded"
    return {"status": status, "prompt_version": config.PROMPT_VERSION, **checks}
