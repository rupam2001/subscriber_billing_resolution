"""Curate the knowledge base: resolved, not reopened, CSAT ≥ 4, not in the golden set → gold.kb_tickets.

    python -m spark_jobs.curate_kb

Writes the Delta table, a meta.lineage row, and the Postgres mirror (gold.kb_tickets).
"""
import csv
import uuid

from pyspark.sql import functions as F

import config
from data_gen.templates import CATEGORY_OF_CODE
from spark_jobs.common import delta_version, get_spark, log, path, pg_connect
from spark_jobs.publish_serving import to_pg

if __name__ == "__main__":
    spark = get_spark("curate_kb")
    golden = [x["ticket_id"] for x in csv.DictReader(open(f"{config.DATA_DIR}/meta/ground_truth.csv")) if x["is_golden"] == "True"]
    t = spark.read.format("delta").load(path("silver", "tickets"))
    subs = spark.read.format("delta").load(path("silver", "subscribers"))
    plans = spark.read.format("delta").load(path("silver", "plans")).select("plan_id", "plan_type")
    category = F.create_map(*[F.lit(x) for kv in CATEGORY_OF_CODE.items() for x in kv])
    kb = (t.filter("status = 'resolved' and not reopened and csat >= 4 and resolution_code is not null")
          .filter(~F.col("ticket_id").isin(golden))
          .join(subs.select("subscriber_id", "plan_id"), "subscriber_id").join(plans, "plan_id")
          .select("ticket_id", "subscriber_id", category[F.col("resolution_code")].alias("category"), "plan_type",
                  "complaint_text", "resolution_text", "resolution_code"))
    kb = kb.withColumn("row_hash", F.sha2(F.concat_ws("|", "complaint_text", "resolution_text", "resolution_code", "category", "plan_type"), 256))
    target = path("gold", "kb_tickets")
    kb.write.format("delta").mode("overwrite").save(target)
    with pg_connect() as c:
        c.execute("insert into meta.lineage (target_table, source_tables, job_run_id, delta_version) values (%s,%s,%s,%s)",
                  ("gold.kb_tickets", ["silver.tickets", "silver.subscribers", "silver.plans"], uuid.uuid4().hex[:12], delta_version(spark, target)))
    to_pg(spark, {"gold.kb_tickets": ("gold", "kb_tickets", ["ticket_id", "subscriber_id", "category", "plan_type",
                                                             "complaint_text", "resolution_text", "resolution_code", "row_hash"])})
    log.info("curate_tickets: %s of %s tickets curated (%d golden held out)", f"{kb.count():,}", f"{t.count():,}", len(golden))
    spark.stop()
