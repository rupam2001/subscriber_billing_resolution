"""Briefing number check: any number the model writes must exist in the inputs computed from gold."""
from briefing.generate_briefing import number_check

DATA = {"week_start": "2026-11-23", "totals": {"anomalies_this_week": 44, "change_pct": -39.7},
        "categories": [{"label": "Duplicate charges", "this_week": 13, "last_week": 9, "change_pct": 44.4,
                        "tickets": [{"complaint": "charged ₹1,299 twice"}]}]}


def nar(text: str) -> dict:
    return {"outline": {"title": "Week of 2026-11-23", "executive_summary": text, "highlights": [], "next_steps": []},
            "sections": []}


def test_quoted_numbers_pass():
    r = number_check(DATA, nar("Anomalies fell to 44, down 39.7 percent; duplicates rose 44.4% to 13 (one paid ₹1,299)."))
    assert r["passed"], r["unmatched"]


def test_invented_number_fails():
    r = number_check(DATA, nar("Anomalies fell to 45, down 40 percent."))
    assert not r["passed"] and {u["number"] for u in r["unmatched"]} == {"45", "40"}


def test_ids_and_small_counts_ignored():
    r = number_check(DATA, nar("See TKT02938 and T0054133 for subscriber S0123; the top 3 plans matter."))
    assert r["passed"], r["unmatched"]
