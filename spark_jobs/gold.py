"""Gold: features, rule-based and Isolation Forest anomaly detection, final anomalies table + lineage.

    python -m spark_jobs.gold features   # gold/features: per-subscriber monthly features
    python -m spark_jobs.gold rules      # gold/_rule_flags: one Spark SQL rule per anomaly type
    python -m spark_jobs.gold iforest    # gold/_iforest_flags: Isolation Forest on the features
    python -m spark_jobs.gold write      # gold/subscriber_anomalies (+ meta.lineage, rule recall vs ground truth)

detected_ts = when the anomaly became visible (latest evidence txn), so tools can filter "as of" a date.
"""
import csv
import sys
import uuid

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

import config
from spark_jobs.common import delta_version, get_spark, log, path, pg_connect

RULES = {
    "duplicate_charge": """
        select a.subscriber_id, array(a.txn_id, b.txn_id) as txn_ids, b.txn_ts as detected_ts
        from ledger a join ledger b
          on a.subscriber_id = b.subscriber_id and a.txn_type = 'PLAN_DEBIT' and b.txn_type = 'PLAN_DEBIT'
         and a.plan_id = b.plan_id and a.amount = b.amount and b.txn_ts > a.txn_ts
         and b.txn_ts <= a.txn_ts + interval 24 hours
        where a.description not like '%failed%' and b.description not like '%failed%'""",
    "offer_not_applied": """
        select d.subscriber_id, array(d.txn_id) as txn_ids, d.txn_ts as detected_ts
        from ledger d join offers o on d.offer_id = o.offer_id and o.offer_type = 'data_pack'
        where d.txn_type = 'ADDON_DEBIT' and not exists (
          select 1 from ledger b where b.subscriber_id = d.subscriber_id and b.offer_id = d.offer_id
            and b.txn_type = 'OFFER_BENEFIT' and b.txn_ts between d.txn_ts and d.txn_ts + interval 60 minutes)""",
    "missing_credit": """
        select f.subscriber_id, array(f.txn_id) as txn_ids, f.txn_ts as detected_ts
        from ledger f
        where f.txn_type = 'PLAN_DEBIT' and f.description like '%refund initiated%' and not exists (
          select 1 from ledger r where r.subscriber_id = f.subscriber_id and r.txn_type = 'REFUND'
            and r.amount = f.amount and r.txn_ts between f.txn_ts and f.txn_ts + interval 7 days)""",
    "wrong_plan_charge": """
        select l.subscriber_id, array(l.txn_id) as txn_ids, l.txn_ts as detected_ts
        from ledger l join subscribers s on l.subscriber_id = s.subscriber_id join plans p on s.plan_id = p.plan_id
        where l.txn_type = 'PLAN_DEBIT' and l.description not like '%failed%' and l.amount <> p.price""",
    "addon_unsubscribe": """
        select d.subscriber_id, collect_list(d.txn_id) as txn_ids, max(d.txn_ts) as detected_ts
        from ledger d join ledger x
          on d.subscriber_id = x.subscriber_id and d.offer_id = x.offer_id
         and x.txn_type = 'ADDON_DEACTIVATE' and d.txn_type = 'ADDON_DEBIT' and d.txn_ts > x.txn_ts
        group by d.subscriber_id, d.offer_id""",
}


def views(spark: SparkSession) -> None:
    for t in ("ledger", "plans", "offers", "subscribers"):
        spark.read.format("delta").load(path("silver", t)).createOrReplaceTempView(t)


def features(spark: SparkSession) -> None:
    views(spark)
    df = spark.sql("""
        select subscriber_id, date_format(txn_ts, 'yyyy-MM') as month,
               sum(case when txn_type like '%DEBIT' then 1 else 0 end) as debit_count,
               sum(case when txn_type like '%DEBIT' then amount else 0 end) as total_debit,
               sum(case when txn_type in ('CREDIT', 'REFUND') then amount else 0 end)
                 / greatest(sum(case when txn_type like '%DEBIT' then amount else 0 end), 1) as credits_to_debits,
               count(distinct case when txn_type = 'PLAN_DEBIT' then concat(plan_id, cast(amount as string)) end) as distinct_plans_charged
        from ledger group by subscriber_id, date_format(txn_ts, 'yyyy-MM')""")
    df.write.format("delta").mode("overwrite").save(path("gold", "features"))
    log.info("gold.features: %s subscriber-months", f"{df.count():,}")


def rules(spark: SparkSession) -> None:
    views(spark)
    parts = [spark.sql(sql).withColumn("anomaly_type", F.lit(kind)) for kind, sql in RULES.items()]
    df = parts[0]
    for p in parts[1:]:
        df = df.unionByName(p)
    df = df.withColumn("method", F.lit("rule")).withColumn("score", F.lit(1.0))
    df.write.format("delta").mode("overwrite").save(path("gold", "_rule_flags"))
    counts = {r["anomaly_type"]: r["count"] for r in df.groupBy("anomaly_type").count().collect()}
    log.info("rule_detection: %s flags %s", f"{sum(counts.values()):,}", counts)


def iforest(spark: SparkSession) -> None:
    from sklearn.ensemble import IsolationForest
    pdf = (spark.read.format("delta").load(path("gold", "features")).toPandas()
           .sort_values(["subscriber_id", "month"]).reset_index(drop=True))  # deterministic input order
    cols = ["debit_count", "total_debit", "credits_to_debits", "distinct_plans_charged"]
    model = IsolationForest(contamination=0.03, random_state=config.SEED).fit(pdf[cols])
    pdf["score"] = -model.score_samples(pdf[cols])
    flagged = pdf[model.predict(pdf[cols]) == -1]
    out = spark.createDataFrame(flagged[["subscriber_id", "month", "score"]])
    out = (out.withColumn("anomaly_type", F.lit("unusual_monthly_pattern"))
           .withColumn("txn_ids", F.array().cast("array<string>"))
           .withColumn("detected_ts", F.to_timestamp(F.concat(F.col("month"), F.lit("-28"))))
           .withColumn("method", F.lit("iforest")).drop("month"))
    out.write.format("delta").mode("overwrite").save(path("gold", "_iforest_flags"))
    log.info("iforest_detection: %d of %s subscriber-months flagged (contamination 0.03)", len(flagged), f"{len(pdf):,}")


def write(spark: SparkSession) -> None:
    cols = ["subscriber_id", "anomaly_type", "txn_ids", "detected_ts", "method", "score"]
    df = (spark.read.format("delta").load(path("gold", "_rule_flags")).select(cols)
          .unionByName(spark.read.format("delta").load(path("gold", "_iforest_flags")).select(cols)))
    target = path("gold", "subscriber_anomalies")
    df.write.format("delta").mode("overwrite").save(target)
    run_id = uuid.uuid4().hex[:12]
    with pg_connect() as c:
        c.execute("insert into meta.lineage (target_table, source_tables, job_run_id, delta_version) values (%s,%s,%s,%s)",
                  ("gold.subscriber_anomalies", ["silver.ledger", "silver.plans", "silver.offers", "silver.subscribers", "gold.features"],
                   run_id, delta_version(spark, target)))
    # Rule recall against the generator's ground truth (an eval signal, logged for the story)
    flags = {(r["anomaly_type"], t) for r in df.filter("method = 'rule'").collect() for t in r["txn_ids"]}
    gt = [x for x in csv.DictReader(open(f"{config.DATA_DIR}/meta/ground_truth.csv")) if x["category"] != "general_query"]
    hit = sum(all((x["category"], t) in flags for t in x["evidence_txn_ids"].split("|")) for x in gt)
    log.info("gold.subscriber_anomalies: %s rows written (run %s); rule recall vs ground truth %.3f (n = %d)",
             f"{df.count():,}", run_id, hit / max(len(gt), 1), len(gt))


if __name__ == "__main__":
    step = sys.argv[1]
    spark = get_spark(f"gold_{step}")
    {"features": features, "rules": rules, "iforest": iforest, "write": write}[step](spark)
    spark.stop()
