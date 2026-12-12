"""Publish serving copies: gold + reference → Postgres (fast parameterized tool reads), ledger → Elasticsearch.

    python -m spark_jobs.publish_serving            # anomalies, subscribers, plans, offers + ES ledger
    python -m spark_jobs.publish_serving kb         # gold.kb_tickets mirror (called by dag_03)

Postgres tables are truncated and re-filled in one transaction, so grants (copilot_ro) stay in place.
The ES ledger index holds the full synthetic history (6 months) so "as of" lookups work for old tickets;
in production this would be the last 90 days.
"""
import sys

from elasticsearch import Elasticsearch, helpers
from pyspark.sql import SparkSession

import config
from common_es import LEDGER_INDEX, ensure_index
from spark_jobs.common import get_spark, log, path, pg_connect

import logging
logging.getLogger("elastic_transport").setLevel(logging.WARNING)


def copy_table(conn, table: str, cols: list[str], rows: list) -> None:
    conn.execute(f"TRUNCATE {table}")
    with conn.cursor().copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
        for r in rows:
            cp.write_row(r)


def to_pg(spark: SparkSession, tables: dict[str, tuple[str, str, list[str]]]) -> None:
    with pg_connect() as conn:
        for pg_table, (layer, name, cols) in tables.items():
            rows = [tuple(r[c] for c in cols) for r in spark.read.format("delta").load(path(layer, name)).select(cols).collect()]
            copy_table(conn, pg_table, cols, rows)
            log.info("published %s: %s rows", pg_table, f"{len(rows):,}")


def ledger_to_es(spark: SparkSession) -> None:
    es = Elasticsearch(config.ES_URL)
    ensure_index(es, LEDGER_INDEX)
    cols = ["txn_id", "subscriber_id", "txn_ts", "txn_type", "amount", "plan_id", "offer_id", "description"]
    rows = spark.read.format("delta").load(path("silver", "ledger")).select(cols).toLocalIterator()
    actions = ({"_index": LEDGER_INDEX, "_id": r["txn_id"], "_source": {**r.asDict(), "txn_ts": r["txn_ts"].isoformat()}} for r in rows)
    ok, errors = helpers.bulk(es, actions, chunk_size=2000, raise_on_error=False)
    es.indices.refresh(index=LEDGER_INDEX)
    log.info("indexed ledger to ES: %s docs, %d errors", f"{ok:,}", len(errors))


if __name__ == "__main__":
    spark = get_spark("publish_serving")
    if sys.argv[1:] == ["kb"]:
        to_pg(spark, {"gold.kb_tickets": ("gold", "kb_tickets", ["ticket_id", "subscriber_id", "category", "plan_type",
                                                                  "complaint_text", "resolution_text", "resolution_code", "row_hash"])})
    else:
        to_pg(spark, {
            "ref.plans": ("silver", "plans", ["plan_id", "name", "plan_type", "price", "validity_days", "data_gb"]),
            "ref.offers": ("silver", "offers", ["offer_id", "name", "offer_type", "price", "benefit"]),
            "gold.subscribers": ("silver", "subscribers", ["subscriber_id", "plan_id", "circle", "join_date"]),
            "gold.subscriber_anomalies": ("gold", "subscriber_anomalies", ["subscriber_id", "anomaly_type", "txn_ids", "detected_ts", "method", "score"]),
        })
        ledger_to_es(spark)
    spark.stop()
