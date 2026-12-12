from airflow import DAG

from common import DEFAULTS, SILVER_READY, START, task

with DAG(
    "dag_01_ingest",
    schedule="@once",  # runs once on first boot; trigger again any time from the UI or the system map
    start_date=START, catchup=False, default_args=DEFAULTS, tags=["ingest"],
    doc_md="""
### Ingest: raw drops → bronze → silver
Generates a seeded batch (ledger CSV + ticket JSONL + ground truth), appends both to **bronze** Delta tables
in parallel, then **silver** casts, dedups, masks PII, computes `row_hash` and runs a Delta `MERGE`
(update only when the hash differs). `dq_checks` writes `meta.dq_results` and fails the run on any violation.
Publishes Dataset `silver_ready`, which triggers `dag_02_anomalies` and `dag_03_build_kb`.
""",
) as dag:
    gen = task("generate_batch", "data_gen.generate --load-meta")
    ledger = task("load_bronze_ledger", "spark_jobs.bronze ledger", heavy=True)
    tickets = task("load_bronze_tickets", "spark_jobs.bronze tickets", heavy=True)
    silver = task("transform_silver", "spark_jobs.silver", heavy=True)
    dq = task("dq_checks", "spark_jobs.dq", heavy=True, outlets=[SILVER_READY])
    gen >> [ledger, tickets] >> silver >> dq
