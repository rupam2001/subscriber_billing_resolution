from airflow import DAG

from common import DEFAULTS, GOLD_PUBLISHED, SILVER_READY, START, task

with DAG(
    "dag_02_anomalies",
    schedule=[SILVER_READY], start_date=START, catchup=False, default_args=DEFAULTS, tags=["ml"],
    doc_md="""
### Anomalies + publish serving
Monthly features → **Spark SQL rules** (one per anomaly type, exact labels) and **Isolation Forest**
(unusual patterns, kept separate as `method = iforest`) in parallel → `gold.subscriber_anomalies` (Delta) with a
`meta.lineage` row and rule recall vs ground truth in the log → `publish_serving` copies gold to Postgres for the
agent's tools and indexes the ledger into Elasticsearch.
""",
) as dag:
    feats = task("build_features", "spark_jobs.gold features", heavy=True)
    rules = task("rule_detection", "spark_jobs.gold rules", heavy=True)
    iforest = task("iforest_detection", "spark_jobs.gold iforest", heavy=True)
    write = task("write_gold_anomalies", "spark_jobs.gold write", heavy=True)
    publish = task("publish_serving", "spark_jobs.publish_serving", heavy=True, outlets=[GOLD_PUBLISHED])
    feats >> [rules, iforest] >> write >> publish
