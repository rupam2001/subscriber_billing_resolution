"""MCP server exposing the copilot's four read-only billing tools (same functions as the API loop).

Run (stdio), e.g. from Claude Code on the host:
    claude mcp add billing-copilot -- docker compose -f <repo>/docker-compose.yml exec -T api python -m app.mcp_server
"""
import logging

from mcp.server.fastmcp import FastMCP

from app import tools

logging.getLogger("elastic_transport").setLevel(logging.WARNING)
mcp = FastMCP("billing-copilot")


@mcp.tool()
def get_subscriber_ledger(subscriber_id: str, days: int = 30) -> list[dict]:
    """Billing ledger rows for one telecom subscriber (ID like S0123) over the last `days` days (1-90, newest first,
    max 200 rows): txn_id, txn_ts, txn_type, amount in INR, plan_id, offer_id, description."""
    return tools.get_subscriber_ledger(subscriber_id, days)


@mcp.tool()
def get_billing_anomalies(subscriber_id: str) -> list[dict]:
    """Billing anomalies detected by the nightly pipeline for one subscriber: type (duplicate_charge, offer_not_applied,
    missing_credit, wrong_plan_charge, addon_unsubscribe, unusual_monthly_pattern), txn_ids, method (rule|iforest), score."""
    return tools.get_billing_anomalies(subscriber_id)


@mcp.tool()
def get_plan_offer_details(plan_id: str = "", offer_id: str = "") -> dict:
    """Reference details of a plan (ID like P03: price, validity, data) or an offer (ID like O07: price, benefit).
    Give exactly one of the two."""
    return tools.get_plan_offer_details(plan_id or None, offer_id or None)


@mcp.tool()
def search_similar_tickets(query: str, category: str = "", k: int = 5) -> list[dict]:
    """Search resolved past billing tickets similar to `query` (hybrid keyword + semantic, reranked). Optional category
    filter: duplicate_charge, offer_not_applied, missing_credit, wrong_plan_charge, addon_unsubscribe, general_query."""
    return tools.search_similar_tickets(query, category or None, k)


if __name__ == "__main__":
    mcp.run()
