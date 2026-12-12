"""Elasticsearch index names and mappings, shared by the pipelines and the API."""
from elasticsearch import Elasticsearch

LEDGER_INDEX = "ledger"
KB_INDEX = "kb_tickets"
EMBED_DIMS = 384

MAPPINGS = {
    LEDGER_INDEX: {"properties": {
        "txn_id": {"type": "keyword"}, "subscriber_id": {"type": "keyword"}, "txn_ts": {"type": "date"},
        "txn_type": {"type": "keyword"}, "amount": {"type": "double"}, "plan_id": {"type": "keyword"},
        "offer_id": {"type": "keyword"}, "description": {"type": "text"},
    }},
    KB_INDEX: {"properties": {
        "ticket_id": {"type": "keyword"}, "subscriber_id": {"type": "keyword"}, "category": {"type": "keyword"},
        "plan_type": {"type": "keyword"}, "resolution_code": {"type": "keyword"}, "row_hash": {"type": "keyword"},
        "text": {"type": "text"}, "complaint_text": {"type": "text"}, "resolution_text": {"type": "text"},
        "embedding": {"type": "dense_vector", "dims": EMBED_DIMS, "index": True, "similarity": "cosine"},
    }},
}


def ensure_index(es: Elasticsearch, name: str) -> None:
    if not es.indices.exists(index=name):
        es.indices.create(index=name, mappings=MAPPINGS[name], settings={"number_of_shards": 1, "number_of_replicas": 0})
