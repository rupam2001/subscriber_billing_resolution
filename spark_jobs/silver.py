"""Silver: cast types, dedup, mask PII, compute row_hash, Delta MERGE (update only when the hash differs).

    python -m spark_jobs.silver

Also writes the small reference tables (plans, offers, subscribers) to silver as full snapshots.
"""
from delta.tables import DeltaTable
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

import config
from app.pii import PATTERNS
from spark_jobs.common import get_spark, log, path

LEDGER_COLS = ["txn_id", "subscriber_id", "txn_ts", "txn_type", "amount", "plan_id", "offer_id", "description", "source_system"]
TICKET_COLS = ["ticket_id", "subscriber_id", "created_ts", "channel", "complaint_text", "agent_notes", "resolution_text",
               "resolution_code", "status", "reopened", "csat"]


def mask(col: str):
    c = F.col(col)
    for pattern, token in PATTERNS:
        c = F.regexp_replace(c, pattern, token)
    return c


def blank_to_null(col: str):
    return F.when(F.trim(F.col(col)) == "", None).otherwise(F.col(col)).alias(col)


def latest_per_key(df: DataFrame, key: str) -> DataFrame:
    w = Window.partitionBy(key).orderBy(F.col("ingested_at").desc(), F.col("source_file").desc())
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def with_hash(df: DataFrame, cols: list[str]) -> DataFrame:
    return df.withColumn("row_hash", F.sha2(F.concat_ws("|", *[F.coalesce(F.col(c).cast("string"), F.lit("")) for c in cols]), 256))


def merge(spark: SparkSession, df: DataFrame, table: str, key: str) -> str:
    target = path("silver", table)
    if not DeltaTable.isDeltaTable(spark, target):
        df.write.format("delta").save(target)
        return f"created with {df.count():,} rows"
    (DeltaTable.forPath(spark, target).alias("t")
     .merge(df.alias("s"), f"t.{key} = s.{key}")
     .whenMatchedUpdateAll(condition="t.row_hash <> s.row_hash")
     .whenNotMatchedInsertAll()
     .execute())
    m = DeltaTable.forPath(spark, target).history(1).collect()[0]["operationMetrics"]
    return f"merged: {m.get('numTargetRowsInserted', 0)} inserted, {m.get('numTargetRowsUpdated', 0)} updated"


def ledger(spark: SparkSession) -> str:
    raw = spark.read.format("delta").load(path("bronze", "ledger_raw"))
    df = (latest_per_key(raw, "txn_id")
          .select(
              F.col("txn_id"), F.col("subscriber_id"),
              F.to_timestamp("txn_ts").alias("txn_ts"), F.upper("txn_type").alias("txn_type"),
              F.col("amount").cast("double").alias("amount"),
              blank_to_null("plan_id"), blank_to_null("offer_id"),
              mask("description").alias("description"), F.col("source_system")))
    return merge(spark, with_hash(df, LEDGER_COLS), "ledger", "txn_id")


def tickets(spark: SparkSession) -> str:
    raw = spark.read.format("delta").load(path("bronze", "tickets_raw"))
    df = (latest_per_key(raw, "ticket_id")
          .select(
              "ticket_id", "subscriber_id", F.to_timestamp("created_ts").alias("created_ts"), "channel",
              mask("complaint_text").alias("complaint_text"), mask("agent_notes").alias("agent_notes"),
              mask("resolution_text").alias("resolution_text"),
              blank_to_null("resolution_code"), "status",
              F.col("reopened").cast("boolean").alias("reopened"), F.col("csat").cast("int").alias("csat")))
    return merge(spark, with_hash(df, TICKET_COLS), "tickets", "ticket_id")


def reference(spark: SparkSession) -> str:
    for name in ("plans", "offers", "subscribers"):
        (spark.read.option("header", True).option("inferSchema", True).csv(f"{config.DATA_DIR}/ref/{name}.csv")
         .write.format("delta").mode("overwrite").option("overwriteSchema", True).save(path("silver", name)))
    return "plans, offers, subscribers snapshotted"


if __name__ == "__main__":
    spark = get_spark("silver")
    log.info("silver.ledger: %s", ledger(spark))
    log.info("silver.tickets: %s", tickets(spark))
    log.info("silver reference: %s", reference(spark))
    spark.stop()
