from airflow import DAG

from common import DEFAULTS, KB_READY, SILVER_READY, START, task

with DAG(
    "dag_03_build_kb",
    schedule=[SILVER_READY], start_date=START, catchup=False, default_args=DEFAULTS, tags=["genai"],
    doc_md="""
### Build the knowledge base
Curates resolved tickets (not reopened, CSAT ≥ 4, golden set held out) into `gold.kb_tickets` (Delta + Postgres
mirror), embeds only new or changed ones (by `row_hash`) with MiniLM, and upserts them into the Elasticsearch
`kb_tickets` index (BM25 text + 384-d vector). Publishes Dataset `kb_ready`.
""",
) as dag:
    curate = task("curate_tickets", "spark_jobs.curate_kb", heavy=True)
    select = task("select_new_or_changed", "pipelines.build_kb select")
    embed = task("embed_batch", "pipelines.build_kb embed", heavy=True)
    upsert = task("upsert_es_kb", "pipelines.build_kb upsert")
    stats = task("kb_stats", "pipelines.build_kb stats", outlets=[KB_READY])
    curate >> select >> embed >> upsert >> stats
