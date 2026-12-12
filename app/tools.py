"""The agent's four read-only tools (TRD §6). Same functions back the API loop and the MCP server.

Safety: IDs validated by regex, fixed query templates, parameterized SQL, read-only DB role, row caps.
`as_of` limits what the tools can see to what existed when the complaint was raised (eval replays history).
"""
import re
from datetime import datetime, timedelta

from app import retrieval
from app.db import es, pg_ro
from common_es import LEDGER_INDEX

SUB_RE = re.compile(r"^S\d{4}$")
PLAN_RE = re.compile(r"^P\d{2}$")
OFFER_RE = re.compile(r"^O\d{2}$")
MAX_LEDGER_ROWS = 200


class ToolError(ValueError):
    """Bad arguments. Returned to the model as an is_error tool result, never raised to the user."""


def _sub(subscriber_id: str) -> str:
    if not isinstance(subscriber_id, str) or not SUB_RE.match(subscriber_id):
        raise ToolError(f"invalid subscriber_id {subscriber_id!r}: expected S followed by 4 digits, e.g. S0123")
    return subscriber_id


def latest_txn_ts(subscriber_id: str) -> str | None:
    r = es().search(index=LEDGER_INDEX, size=1, source=["txn_ts"], sort=[{"txn_ts": "desc"}],
                    query={"term": {"subscriber_id": _sub(subscriber_id)}})["hits"]["hits"]
    return r[0]["_source"]["txn_ts"] if r else None


def search_similar_tickets(query: str, category: str | None = None, k: int = 5) -> list[dict]:
    if not query or not query.strip():
        raise ToolError("query must not be empty")
    hits = retrieval.search(query[:1000], category or None, max(1, min(int(k), 10)))
    return [{"ticket_id": h["ticket_id"], "category": h["category"], "resolution_code": h["resolution_code"],
             "complaint": h["complaint_text"], "resolution": h["resolution_text"]} for h in hits]


def get_subscriber_ledger(subscriber_id: str, days: int = 30, as_of: str | None = None) -> list[dict]:
    sid = _sub(subscriber_id)
    days = max(1, min(int(days), 90))
    end = datetime.fromisoformat(as_of) if as_of else datetime.fromisoformat(latest_txn_ts(sid) or datetime.now().isoformat())
    start = end - timedelta(days=days)
    hits = es().search(
        index=LEDGER_INDEX, size=MAX_LEDGER_ROWS, sort=[{"txn_ts": "desc"}],
        source=["txn_id", "txn_ts", "txn_type", "amount", "plan_id", "offer_id", "description"],
        query={"bool": {"filter": [{"term": {"subscriber_id": sid}},
                                   {"range": {"txn_ts": {"gte": start.isoformat(), "lte": end.isoformat()}}}]}},
    )["hits"]["hits"]
    return [h["_source"] for h in hits]


def get_billing_anomalies(subscriber_id: str, as_of: str | None = None) -> list[dict]:
    sid = _sub(subscriber_id)
    sql = ("SELECT anomaly_type, txn_ids, detected_ts, method, round(score::numeric, 3)::float AS score "
           "FROM gold.subscriber_anomalies WHERE subscriber_id = %s"
           + (" AND detected_ts <= %s" if as_of else "") + " ORDER BY detected_ts DESC LIMIT 50")
    with pg_ro() as conn:
        rows = conn.execute(sql, (sid, as_of) if as_of else (sid,)).fetchall()
    return [{"anomaly_type": a, "txn_ids": t, "detected_ts": d.isoformat(), "method": m, "score": s} for a, t, d, m, s in rows]


def get_plan_offer_details(plan_id: str | None = None, offer_id: str | None = None) -> dict:
    with pg_ro() as conn:
        if plan_id:
            if not PLAN_RE.match(plan_id):
                raise ToolError(f"invalid plan_id {plan_id!r}: expected P followed by 2 digits")
            r = conn.execute("SELECT plan_id, name, plan_type, price::float, validity_days, data_gb::float FROM ref.plans WHERE plan_id = %s", (plan_id,)).fetchone()
            keys = ["plan_id", "name", "plan_type", "price", "validity_days", "data_gb"]
        elif offer_id:
            if not OFFER_RE.match(offer_id):
                raise ToolError(f"invalid offer_id {offer_id!r}: expected O followed by 2 digits")
            r = conn.execute("SELECT offer_id, name, offer_type, price::float, benefit FROM ref.offers WHERE offer_id = %s", (offer_id,)).fetchone()
            keys = ["offer_id", "name", "offer_type", "price", "benefit"]
        else:
            raise ToolError("give plan_id or offer_id")
    if r is None:
        raise ToolError(f"not found: {plan_id or offer_id}")
    return dict(zip(keys, r))


TOOLS = {
    "search_similar_tickets": search_similar_tickets,
    "get_subscriber_ledger": get_subscriber_ledger,
    "get_billing_anomalies": get_billing_anomalies,
    "get_plan_offer_details": get_plan_offer_details,
}
AS_OF_TOOLS = {"get_subscriber_ledger", "get_billing_anomalies"}   # the loop injects as_of; the model never sets it
