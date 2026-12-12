"""Copilot API: POST /suggest, POST /feedback, GET /health (TRD §6)."""
import json
import logging
import threading

from fastapi import FastAPI, HTTPException

import config
from app import agent, llm, retrieval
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
