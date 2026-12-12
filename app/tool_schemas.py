"""Tool definitions written once as plain JSON Schema. Each LLM adapter wraps them in its provider's format."""
from data_gen.templates import CATEGORIES

TOOL_SCHEMAS = [
    {
        "name": "get_subscriber_ledger",
        "description": ("Billing ledger rows for one subscriber over the last `days` days (max 90, newest first, at most 200 rows). "
                        "Each row has txn_id, txn_ts, txn_type (PLAN_DEBIT, ADDON_DEBIT, OFFER_BENEFIT, CREDIT, REFUND, ADDON_DEACTIVATE), "
                        "amount in INR, plan_id, offer_id and description. Use it to find the transactions the complaint is about; "
                        "cite their txn_id values."),
        "parameters": {
            "type": "object",
            "properties": {
                "subscriber_id": {"type": "string", "description": "S followed by 4 digits, e.g. S0123"},
                "days": {"type": "integer", "description": "Look-back window in days, 1-90. Default 30."},
            },
            "required": ["subscriber_id", "days"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_billing_anomalies",
        "description": ("Anomalies the nightly pipeline detected for one subscriber: anomaly_type (duplicate_charge, offer_not_applied, "
                        "missing_credit, wrong_plan_charge, addon_unsubscribe, unusual_monthly_pattern), the txn_ids involved, "
                        "detection method (rule or iforest) and score. A rule hit is strong evidence; an iforest hit is only a hint."),
        "parameters": {
            "type": "object",
            "properties": {"subscriber_id": {"type": "string", "description": "S followed by 4 digits"}},
            "required": ["subscriber_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_plan_offer_details",
        "description": "Reference details of a plan (price, validity, data) or an offer (price, benefit). Give exactly one of plan_id or offer_id.",
        "parameters": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string", "description": "P followed by 2 digits, e.g. P03. Empty string if unused."},
                "offer_id": {"type": "string", "description": "O followed by 2 digits, e.g. O07. Empty string if unused."},
            },
            "required": ["plan_id", "offer_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_similar_tickets",
        "description": ("Search resolved past tickets similar to a query (hybrid keyword + semantic search, reranked). Returns ticket_id, "
                        "category, resolution_code, complaint and resolution text. You already received the top 5 for this complaint; "
                        "call this only to look for a different angle."),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string", "enum": CATEGORIES + [""], "description": "Optional filter; empty string for none."},
                "k": {"type": "integer", "description": "1-10, default 5"},
            },
            "required": ["query", "category", "k"],
            "additionalProperties": False,
        },
    },
]
