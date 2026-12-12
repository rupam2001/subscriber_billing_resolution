"""Shared DAG helpers: every task is `python -m <module>` in the repo, so it also runs without Airflow."""
from datetime import datetime, timedelta

from airflow.datasets import Dataset
from airflow.operators.bash import BashOperator

SILVER_READY = Dataset("lakehouse://silver_ready")
GOLD_PUBLISHED = Dataset("lakehouse://gold_published")
KB_READY = Dataset("es://kb_ready")
CHAMPION_REGISTERED = Dataset("mlflow://champion_registered")

# 2 retries: on an 8 GB Docker VM a Spark JVM is sometimes OOM-killed while other containers load models.
DEFAULTS = {"owner": "copilot", "retries": 2, "retry_delay": timedelta(seconds=45)}
START = datetime(2026, 1, 1)


def task(task_id: str, module_args: str, heavy: bool = False, **kw) -> BashOperator:
    """A task that runs `python -m <module_args>` from the repo root.
    heavy=True (Spark jobs, embedding) → the 1-slot `heavy` pool, so only one big JVM / model runs at a time."""
    return BashOperator(task_id=task_id, bash_command=f"cd /opt/project && python -m {module_args}",
                        pool="heavy" if heavy else "default_pool", **kw)
