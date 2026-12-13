import os

from airflow import DAG

from common import CHAMPION_REGISTERED, DEFAULTS, START, task

# Manual by default: every run spends LLM quota. EVAL_ON_BOOT=true runs it once the classifier is registered.
ON_BOOT = os.environ.get("EVAL_ON_BOOT", "false").lower() == "true"

with DAG(
    "dag_05_evaluate",
    schedule=[CHAMPION_REGISTERED] if ON_BOOT else None, start_date=START, catchup=False,
    default_args=DEFAULTS, tags=["eval"],
    doc_md="""
### Evaluate the copilot
Layer by layer against the generator's ground truth: classifier (TF-IDF, all 200 golden), retrieval ablation
(BM25 / vector / hybrid / hybrid + rerank, all 200), then end-to-end through the API on `EVAL_SAMPLE` golden cases
plus injection and refusal cases, each answer graded by an LLM judge. Writes `eval/report.md`, appends
`eval/history.md`, logs an MLflow run in `copilot-eval`. Rate-limited keys: the LLM adapter waits out 429s.
""",
) as dag:
    cases = task("load_golden_set", "pipelines.evaluate load")
    clf = task("eval_classifier", "pipelines.evaluate classifier")
    ret = task("eval_retrieval", "pipelines.evaluate retrieval", heavy=True)
    e2e = task("eval_agent_end_to_end", "pipelines.evaluate agent", retries=0)   # a retry would re-spend the quota
    rep = task("log_report", "pipelines.evaluate report")
    cases >> clf >> ret >> e2e >> rep
