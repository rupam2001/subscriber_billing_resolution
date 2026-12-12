"""Embed curated tickets and upsert them into the kb_tickets index (doc id = ticket_id, so re-runs are idempotent).

    python -m pipelines.build_kb select   # tickets whose row_hash is new or changed vs the index
    python -m pipelines.build_kb embed    # MiniLM embeddings of complaint + resolution, batch 64
    python -m pipelines.build_kb upsert   # bulk upsert; delete docs no longer curated
    python -m pipelines.build_kb stats    # doc counts per category
"""
import logging
import sys
from pathlib import Path

import pandas as pd
from elasticsearch import Elasticsearch, helpers

import config
from common_es import KB_INDEX, ensure_index

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("build_kb")
logging.getLogger("elastic_transport").setLevel(logging.WARNING)
WORK = Path(config.DATA_DIR) / "_work"
TODO, EMBEDDED = WORK / "kb_todo.parquet", WORK / "kb_embedded.parquet"


def es() -> Elasticsearch:
    return Elasticsearch(config.ES_URL)


def curated() -> pd.DataFrame:
    import psycopg
    with psycopg.connect(host=config.PG_HOST, dbname=config.WAREHOUSE_DB, user=config.WAREHOUSE_USER, password=config.WAREHOUSE_PASSWORD) as c:
        cur = c.execute("select * from gold.kb_tickets")
        return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])


def select() -> None:
    client = es()
    ensure_index(client, KB_INDEX)
    indexed = {h["_id"]: h["_source"]["row_hash"] for h in helpers.scan(client, index=KB_INDEX, _source=["row_hash"])}
    df = curated()
    todo = df[df.apply(lambda r: indexed.get(r.ticket_id) != r.row_hash, axis=1)]
    WORK.mkdir(parents=True, exist_ok=True)
    todo.to_parquet(TODO, index=False)
    log.info("select_new_or_changed: %d of %d curated tickets need embedding (%d already indexed)", len(todo), len(df), len(indexed))


def embed() -> None:
    from sentence_transformers import SentenceTransformer
    df = pd.read_parquet(TODO)
    if len(df):
        model = SentenceTransformer(config.EMBED_MODEL, device="cpu")
        texts = (df.complaint_text + " " + df.resolution_text).tolist()
        df["embedding"] = list(model.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False))
    df.to_parquet(EMBEDDED, index=False)
    log.info("embed_batch: embedded %d tickets with %s", len(df), config.EMBED_MODEL)


def upsert() -> None:
    client = es()
    df = pd.read_parquet(EMBEDDED)
    actions = [{"_index": KB_INDEX, "_id": r.ticket_id, "_source": {
        "ticket_id": r.ticket_id, "subscriber_id": r.subscriber_id, "category": r.category, "plan_type": r.plan_type,
        "resolution_code": r.resolution_code, "row_hash": r.row_hash, "complaint_text": r.complaint_text,
        "resolution_text": r.resolution_text, "text": f"{r.complaint_text} {r.resolution_text}", "embedding": list(map(float, r.embedding)),
    }} for r in df.itertuples()]
    ok, _ = helpers.bulk(client, actions, chunk_size=500) if actions else (0, [])
    keep = set(curated().ticket_id)
    stale = [h["_id"] for h in helpers.scan(client, index=KB_INDEX, _source=False) if h["_id"] not in keep]
    if stale:
        helpers.bulk(client, ({"_op_type": "delete", "_index": KB_INDEX, "_id": i} for i in stale))
    client.indices.refresh(index=KB_INDEX)
    log.info("upsert_es_kb: upserted %d docs, deleted %d stale", ok, len(stale))


def stats() -> None:
    r = es().search(index=KB_INDEX, size=0, aggs={"c": {"terms": {"field": "category"}}})
    counts = {b["key"]: b["doc_count"] for b in r["aggregations"]["c"]["buckets"]}
    log.info("kb_stats: %d docs %s", r["hits"]["total"]["value"], counts)


if __name__ == "__main__":
    {"select": select, "embed": embed, "upsert": upsert, "stats": stats}[sys.argv[1]]()
