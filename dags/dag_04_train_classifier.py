from airflow import DAG

from common import CHAMPION_REGISTERED, DEFAULTS, KB_READY, START, task

with DAG(
    "dag_04_train_classifier",
    schedule=[KB_READY], start_date=START, catchup=False, default_args=DEFAULTS, tags=["ml"],
    doc_md="""
### Train the fallback classifier
TF-IDF + logistic regression on labelled tickets (golden set excluded). Logs macro F1, per-class F1 and a
confusion matrix to MLflow, then registers the model as `ticket-classifier@champion`. The API uses Haiku first
and this model when the API call fails. Publishes Dataset `champion_registered`.
""",
) as dag:
    split = task("build_train_test_split", "pipelines.train_classifier split")
    train = task("train_baseline_tfidf", "pipelines.train_classifier train")
    register = task("register_champion", "pipelines.train_classifier register", outlets=[CHAMPION_REGISTERED])
    split >> train >> register
