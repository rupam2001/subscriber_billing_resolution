"""Bronze: append raw drops to Delta as received, plus ingested_at and source_file.

    python -m spark_jobs.bronze ledger
    python -m spark_jobs.bronze tickets

Files already in bronze (same source_file) are skipped, so re-runs don't re-append the same drop.
"""
import sys

from delta.tables import DeltaTable
from pyspark.sql import functions as F

import config
from spark_jobs.common import get_spark, log, path

SOURCES = {
    "ledger": ("csv", f"{config.DATA_DIR}/ledger/*.csv", "ledger_raw"),
    "tickets": ("json", f"{config.DATA_DIR}/tickets/*.jsonl", "tickets_raw"),
}


def run(name: str) -> None:
    fmt, src, table = SOURCES[name]
    spark = get_spark(f"bronze_{name}")
    reader = spark.read.option("header", True).option("inferSchema", False) if fmt == "csv" else spark.read
    df = (reader.format(fmt).load(src)  # bronze keeps raw values (strings) — typing happens in silver
          .withColumn("source_file", F.element_at(F.split(F.input_file_name(), "/"), -1))
          .withColumn("ingested_at", F.current_timestamp()))
    target = path("bronze", table)
    if DeltaTable.isDeltaTable(spark, target):
        seen = spark.read.format("delta").load(target).select("source_file").distinct()
        df = df.join(seen, "source_file", "left_anti")
    n = df.count()
    if n:
        df.write.format("delta").mode("append").option("mergeSchema", True).save(target)
    files = df.select("source_file").distinct().count()
    log.info("bronze.%s: appended %s rows from %d new file(s), 0 rejected", table, f"{n:,}", files)
    spark.stop()


if __name__ == "__main__":
    run(sys.argv[1])
