"""TF-IDF + logistic regression ticket classifier, the fallback when the Haiku classifier call fails.

    python -m pipelines.train_classifier split      # stratified 80/20 split of labelled tickets, golden set excluded
    python -m pipelines.train_classifier train      # fit, log params / macro F1 / per-class F1 / confusion matrix to MLflow
    python -m pipelines.train_classifier register   # register the run's model and point alias `champion` at it
"""
import json
import logging
import sys
from pathlib import Path

import pandas as pd

import config
from app.pii import mask
from data_gen.templates import CATEGORIES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("train_classifier")
WORK = Path(config.DATA_DIR) / "_work"


def split() -> None:
    from sklearn.model_selection import train_test_split
    tickets = pd.read_json(Path(config.DATA_DIR) / "tickets/tickets_batch_0001.jsonl", lines=True)
    gt = pd.read_csv(Path(config.DATA_DIR) / "meta/ground_truth.csv")
    df = tickets.merge(gt[["ticket_id", "category", "is_golden"]], on="ticket_id")
    df = df[~df.is_golden]
    df["text"] = df.complaint_text.map(mask)
    train, test = train_test_split(df[["ticket_id", "text", "category"]], test_size=0.2, stratify=df.category, random_state=config.SEED)
    WORK.mkdir(parents=True, exist_ok=True)
    train.to_parquet(WORK / "clf_train.parquet", index=False)
    test.to_parquet(WORK / "clf_test.parquet", index=False)
    log.info("build_train_test_split: %d train, %d test (golden set excluded)", len(train), len(test))


def train() -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import mlflow
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import ConfusionMatrixDisplay, classification_report, f1_score
    from sklearn.pipeline import Pipeline

    tr, te = pd.read_parquet(WORK / "clf_train.parquet"), pd.read_parquet(WORK / "clf_test.parquet")
    params = {"ngram_range": (1, 2), "min_df": 2, "sublinear_tf": True, "C": 4.0}
    model = Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=params["ngram_range"], min_df=params["min_df"], sublinear_tf=params["sublinear_tf"])),
        ("lr", LogisticRegression(C=params["C"], max_iter=2000)),
    ]).fit(tr.text, tr.category)
    pred = model.predict(te.text)
    macro = f1_score(te.category, pred, average="macro")
    report = classification_report(te.category, pred, output_dict=True)
    mlflow.set_tracking_uri(config.MLFLOW_URL)
    mlflow.set_experiment(config.CLASSIFIER_NAME)
    with mlflow.start_run(run_name="tfidf_logreg") as run:
        mlflow.log_params({**params, "n_train": len(tr), "n_test": len(te)})
        mlflow.log_metric("macro_f1", macro)
        for c in CATEGORIES:
            mlflow.log_metric(f"f1_{c}", report[c]["f1-score"])
        fig, ax = plt.subplots(figsize=(8, 7))
        ConfusionMatrixDisplay.from_predictions(te.category, pred, labels=CATEGORIES, xticks_rotation=45, ax=ax, colorbar=False)
        fig.tight_layout()
        mlflow.log_figure(fig, "confusion_matrix.png")
        mlflow.sklearn.log_model(model, "model")
    (WORK / "clf_run.json").write_text(json.dumps({"run_id": run.info.run_id, "macro_f1": macro}))
    log.info("train_baseline_tfidf: macro F1 %.3f (n = %d test), run %s", macro, len(te), run.info.run_id)


def register() -> None:
    import mlflow
    from mlflow import MlflowClient
    mlflow.set_tracking_uri(config.MLFLOW_URL)
    run = json.loads((WORK / "clf_run.json").read_text())
    mv = mlflow.register_model(f"runs:/{run['run_id']}/model", config.CLASSIFIER_NAME)
    MlflowClient().set_registered_model_alias(config.CLASSIFIER_NAME, "champion", mv.version)
    log.info("register_champion: %s v%s is now @champion (macro F1 %.3f)", config.CLASSIFIER_NAME, mv.version, run["macro_f1"])


if __name__ == "__main__":
    {"split": split, "train": train, "register": register}[sys.argv[1]]()
