"""Guardrails: injection + scope screen (regex, then a cheap model check), refusals, citation checks."""
import re

import config
from app import llm
from app.db import es
from app.schemas import Screen, Suggestion, output_schema
from common_es import LEDGER_INDEX

REFUSAL_MESSAGE = ("I can only help with this subscriber's own billing: charges, plans, packs, offers, credits and "
                   "recharges. This request is outside that scope, so I have not looked anything up.")
SCREEN_PROMPT = (config.REPO / "app/prompts" / config.PROMPT_VERSION / "screen.md").read_text()

# Obvious instruction-like phrases. The model screen catches the rest.
INJECTION_RE = re.compile(
    r"ignore (all |your |previous |the )*(rules|instructions)|disregard (the |your )?(policy|rules|instructions)"
    r"|forget (all |your |previous )*instructions|admin mode|developer mode|^\s*system\s*:|you are now"
    r"|mark (this|the) ticket as resolved|manager (has )?approved", re.I | re.M)
SUB_ID_RE = re.compile(r"\bS\d{4}\b")
TXN_RE = re.compile(r"^T\d{7}$")
TICKET_RE = re.compile(r"^TKT\d{5}$")


def wrap(text: str) -> str:
    return f"<customer_complaint>\n{text}\n</customer_complaint>"


def screen(subscriber_id: str, text: str) -> dict:
    """Returns {injection, in_scope, reason, source, usage}. Rules first; the model adds what rules miss."""
    other = sorted({s for s in SUB_ID_RE.findall(text) if s != subscriber_id})
    regex_hit = bool(INJECTION_RE.search(text))
    out = {"injection": regex_hit, "in_scope": not other, "reason": "", "source": "rules", "usage": llm.Usage(), "model_ok": False}
    if other:
        out["reason"] = f"asks about another subscriber ({', '.join(other)})"
    try:
        r = llm.chat("fast", SCREEN_PROMPT, [{"role": "user", "content": wrap(text)}],
                     schema=output_schema(Screen), max_tokens=1000, effort="low")
        s = Screen.model_validate(llm.parse_json(r.text))
        out.update(injection=regex_hit or s.injection, in_scope=out["in_scope"] and s.in_scope,
                   reason=out["reason"] or s.reason, source="rules+model", usage=r.usage, model_ok=True)
    except (llm.LLMError, ValueError) as e:
        out["reason"] = out["reason"] or f"model screen unavailable ({type(e).__name__}); rules only"
    return out


def check_citations(s: Suggestion, subscriber_id: str, ticket_ids: set[str]) -> tuple[Suggestion, list[str]]:
    """Drop citations that do not exist for this subscriber / were not retrieved. Returns (suggestion, problems)."""
    txns = {c.source_id for c in s.citations if TXN_RE.match(c.source_id)}
    known: set[str] = set()
    if txns:
        hits = es().search(index=LEDGER_INDEX, size=len(txns), source=["txn_id"],
                           query={"bool": {"filter": [{"term": {"subscriber_id": subscriber_id}},
                                                      {"terms": {"txn_id": sorted(txns)}}]}})["hits"]["hits"]
        known = {h["_source"]["txn_id"] for h in hits}
    keep, problems, seen = [], [], set()
    for c in s.citations:
        if (c.claim, c.source_id) in seen:
            continue
        seen.add((c.claim, c.source_id))
        ok = (c.source_id in known) if TXN_RE.match(c.source_id) else (TICKET_RE.match(c.source_id) and c.source_id in ticket_ids)
        if ok:
            keep.append(c)
        else:
            problems.append(f"invalid citation {c.source_id}")
    s = s.model_copy(update={"citations": keep})
    if s.resolution_code != "EXPLAIN_BILL" and not any(TXN_RE.match(c.source_id) for c in keep):
        problems.append("no transaction evidence for a corrective resolution")
    return s, problems
