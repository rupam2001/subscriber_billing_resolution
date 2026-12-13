"""Regression gate (TRD §7): a prompt / model / retrieval change is kept only if resolution-code accuracy and
citation precision do not drop below the saved baseline. Local stand-in for a CI gate.

    make eval        # writes eval/last_run.json
    make test        # this test compares it with eval/baseline.json
    make baseline    # accept the last run as the new baseline
"""
import json
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "eval"
GATED = ("resolution_accuracy", "citation_precision")
TOLERANCE = 0.02   # small samples are noisy: allow two points of slack


def _load(name: str) -> dict:
    path = EVAL / name
    if not path.exists():
        pytest.skip(f"eval/{name} missing: run `make eval` (and `make baseline` once)")
    return json.loads(path.read_text())["metrics"]


@pytest.mark.parametrize("metric", GATED)
def test_no_regression(metric: str) -> None:
    base, last = _load("baseline.json"), _load("last_run.json")
    b, l = base[metric]["value"], last[metric]["value"]
    if b is None:
        pytest.skip(f"baseline has no value for {metric}")
    assert l is not None and l >= b - TOLERANCE, f"{metric} dropped: {l} (n={last[metric]['n']}) vs baseline {b} (n={base[metric]['n']})"
