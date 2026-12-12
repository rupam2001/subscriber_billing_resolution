"""Seeded synthetic data: ledger with injected anomalies, tickets about them, ground truth, eval sets.

    python -m data_gen.generate                 # write files under data/ and eval/
    python -m data_gen.generate --load-meta     # also load ground truth into Postgres meta.ground_truth

Outputs
  data/ref/{plans,offers,subscribers}.csv
  data/ledger/ledger_batch_0001.csv          (~60k rows, a few exact duplicates on purpose)
  data/tickets/tickets_batch_0001.jsonl      (~3k tickets)
  data/meta/ground_truth.csv                 (category, resolution code, evidence txn ids, golden flag)
  eval/golden_set.jsonl  eval/injection_cases.jsonl  eval/refusal_cases.jsonl
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import random
from pathlib import Path

import config
from data_gen import templates as T

log = logging.getLogger("generate")
ROOT = Path(__file__).resolve().parent.parent
START = dt.datetime(2026, 6, 1)
END = dt.datetime(2026, 11, 30, 23, 59)

PLANS = [  # plan_id, name, type, price, validity_days, data_gb
    ("P01", "Smart 199", "prepaid", 199, 28, 1.5), ("P02", "Smart 239", "prepaid", 239, 28, 2.0),
    ("P03", "Smart 299", "prepaid", 299, 28, 2.5), ("P04", "Value 479", "prepaid", 479, 56, 1.5),
    ("P05", "Value 666", "prepaid", 666, 84, 1.5), ("P06", "Max 719", "prepaid", 719, 84, 2.0),
    ("P07", "Postpaid 399", "postpaid", 399, 30, 40), ("P08", "Postpaid 599", "postpaid", 599, 30, 75),
    ("P09", "Family 999", "postpaid", 999, 30, 150), ("P10", "Premium 1499", "postpaid", 1499, 30, 300),
]
OFFERS = [  # offer_id, name, type, price, benefit
    ("O01", "Data Boost 1GB", "data_pack", 19, "1GB data"), ("O02", "Data Boost 2GB", "data_pack", 29, "2GB data"),
    ("O03", "Data Boost 6GB", "data_pack", 58, "6GB data"), ("O04", "Data Boost 12GB", "data_pack", 98, "12GB data"),
    ("O05", "Work From Home 30GB", "data_pack", 181, "30GB data"),
    ("O06", "OTT Basic", "ott_addon", 99, "Basic streaming"), ("O07", "OTT Premium", "ott_addon", 199, "Premium streaming"),
    ("O08", "Music Pro", "ott_addon", 49, "Ad-free music"), ("O09", "Sports Pass", "ott_addon", 149, "Live sports"),
    ("O10", "Cloud 50GB", "ott_addon", 75, "Cloud storage"),
    ("O11", "Cashback 25", "cashback", 199, "₹25 cashback"), ("O12", "Cashback 40", "cashback", 299, "₹40 cashback"),
    ("O13", "Cashback 60", "cashback", 479, "₹60 cashback"), ("O14", "Cashback 80", "cashback", 666, "₹80 cashback"),
    ("O15", "Cashback 100", "cashback", 719, "₹100 cashback"),
]
CIRCLES = ["Delhi", "Mumbai", "Karnataka", "Tamil Nadu", "Kolkata", "UP East", "Gujarat", "Kerala"]
PLAN = {p[0]: p for p in PLANS}
OFFER = {o[0]: o for o in OFFERS}
DATA_PACKS = [o for o in OFFERS if o[2] == "data_pack"]
OTT = [o for o in OFFERS if o[2] == "ott_addon"]
CASHBACK_FOR_PRICE = {o[3]: o for o in OFFERS if o[2] == "cashback"}
ANOMALY_TYPES = T.CATEGORIES[:5]


class Gen:
    def __init__(self, seed: int, n_subs: int, n_tickets: int):
        self.r = random.Random(seed)
        self.n_subs, self.n_tickets = n_subs, n_tickets
        self.ledger: list[dict] = []
        self.by_sub: dict[str, list[dict]] = {}
        self._txn = 0
        self.used: set[str] = set()  # txn ids already used as evidence by another anomaly

    # ── ledger ────────────────────────────────────────────────────────────────
    def txn(self, sub: str, ts: dt.datetime, typ: str, amount: float, plan_id="", offer_id="", desc="", src="OCS") -> dict:
        self._txn += 1
        row = {"txn_id": f"T{self._txn:07d}", "subscriber_id": sub, "txn_ts": ts.replace(microsecond=0), "txn_type": typ,
               "amount": round(float(amount), 2), "plan_id": plan_id, "offer_id": offer_id, "description": desc, "source_system": src}
        self.ledger.append(row)
        self.by_sub.setdefault(sub, []).append(row)
        return row

    def rand_ts(self, a: dt.datetime, b: dt.datetime) -> dt.datetime:
        return a + dt.timedelta(seconds=self.r.randint(0, max(1, int((b - a).total_seconds()))))

    def subscribers(self) -> list[dict]:
        weights = [14, 14, 16, 10, 8, 8, 10, 8, 7, 5]
        subs = []
        for i in range(1, self.n_subs + 1):
            plan = self.r.choices(PLANS, weights)[0]
            join = dt.date(2023, 1, 1) + dt.timedelta(days=self.r.randint(0, 1200))
            subs.append({"subscriber_id": f"S{i:04d}", "plan_id": plan[0], "circle": self.r.choice(CIRCLES), "join_date": join})
        return subs

    def normal_ledger(self, s: dict) -> None:
        sid, plan = s["subscriber_id"], PLAN[s["plan_id"]]
        r = self.r
        if plan[2] == "prepaid":
            t = START + dt.timedelta(days=r.randint(0, plan[4] - 1), hours=r.randint(7, 22), minutes=r.randint(0, 59))
            while t < END:
                self.txn(sid, t, "PLAN_DEBIT", plan[3], plan_id=plan[0], desc=f"{plan[1]} recharge")
                cb = CASHBACK_FOR_PRICE.get(plan[3])
                if cb and r.random() < 0.15:
                    self.txn(sid, t + dt.timedelta(hours=r.randint(1, 20)), "CREDIT", int(cb[4].strip("₹ cashback")),
                             offer_id=cb[0], desc="Cashback credited", src="PAYMENTS")
                t += dt.timedelta(days=plan[4])
        else:
            day = r.randint(1, 27)
            for m in range(6, 12):
                self.txn(sid, dt.datetime(2026, m, day, 9, 0), "PLAN_DEBIT", plan[3], plan_id=plan[0], desc=f"{plan[1]} monthly bill")
        for m in range(6, 12):  # data packs, each with its benefit row
            for _ in range(r.choices(range(9), [6, 10, 14, 16, 16, 14, 10, 8, 6])[0]):
                o = r.choice(DATA_PACKS)
                t = self.rand_ts(dt.datetime(2026, m, 1), dt.datetime(2026, m, 28, 23))
                self.txn(sid, t, "ADDON_DEBIT", o[3], offer_id=o[0], desc=f"{o[1]} purchase")
                self.txn(sid, t + dt.timedelta(minutes=r.randint(1, 30)), "OFFER_BENEFIT", 0, offer_id=o[0],
                         desc=f"{o[4]} credited", src="PROVISIONING")
        if r.random() < 0.35:  # an OTT add-on, maybe deactivated later (normal: charges stop)
            o = r.choice(OTT)
            t = self.rand_ts(START, START + dt.timedelta(days=60))
            stop = self.rand_ts(t + dt.timedelta(days=40), END) if r.random() < 0.5 else END + dt.timedelta(days=1)
            while t < min(stop, END):
                self.txn(sid, t, "ADDON_DEBIT", o[3], offer_id=o[0], desc=f"{o[1]} monthly")
                t += dt.timedelta(days=30)
            if stop < END:
                self.txn(sid, stop, "ADDON_DEACTIVATE", 0, offer_id=o[0], desc=f"{o[1]} deactivated", src="PROVISIONING")
        if r.random() < 0.05:  # a failed recharge that WAS refunded (normal)
            t = self.rand_ts(START, END - dt.timedelta(days=3))
            f = self.txn(sid, t, "PLAN_DEBIT", plan[3], plan_id=plan[0], desc="Recharge failed - refund initiated")
            self.txn(sid, t + dt.timedelta(hours=r.randint(2, 40)), "REFUND", f["amount"], plan_id=plan[0],
                     desc="Refund for failed recharge", src="PAYMENTS")

    # ── anomalies (each returns evidence rows + slots for the ticket) ─────────
    def inject(self, kind: str, s: dict) -> dict | None:
        out = self._inject(kind, s)
        if out:
            self.used.update(e["txn_id"] for e in out["evidence"])
        return out

    def _inject(self, kind: str, s: dict) -> dict | None:
        sid, plan, r = s["subscriber_id"], PLAN[s["plan_id"]], self.r
        rows = [x for x in self.by_sub[sid] if x["txn_id"] not in self.used]
        if kind == "duplicate_charge":
            cands = [x for x in rows if x["txn_type"] == "PLAN_DEBIT" and "failed" not in x["description"] and x["txn_ts"] < END - dt.timedelta(days=2)]
            if not cands:
                return None
            o = r.choice(cands)
            d = self.txn(sid, o["txn_ts"] + dt.timedelta(hours=r.randint(1, 20)), "PLAN_DEBIT", o["amount"], plan_id=o["plan_id"], desc=o["description"])
            return {"evidence": [o, d], "focus": d, "plan": plan[1], "offer": ""}
        if kind == "offer_not_applied":
            cands = [x for x in rows if x["txn_type"] == "ADDON_DEBIT" and OFFER[x["offer_id"]][2] == "data_pack"]
            if not cands:
                return None
            o = r.choice(cands)
            ben = next(x for x in rows if x["txn_type"] == "OFFER_BENEFIT" and x["offer_id"] == o["offer_id"] and dt.timedelta(0) <= x["txn_ts"] - o["txn_ts"] <= dt.timedelta(minutes=30))
            self.by_sub[sid].remove(ben)
            self.ledger.remove(ben)
            return {"evidence": [o], "focus": o, "plan": plan[1], "offer": OFFER[o["offer_id"]][1]}
        if kind == "missing_credit":
            f = self.txn(sid, self.rand_ts(START + dt.timedelta(days=5), END - dt.timedelta(days=6)), "PLAN_DEBIT", plan[3], plan_id=plan[0], desc="Recharge failed - refund initiated")
            return {"evidence": [f], "focus": f, "plan": plan[1], "offer": ""}
        if kind == "wrong_plan_charge":
            cands = [x for x in rows if x["txn_type"] == "PLAN_DEBIT" and "failed" not in x["description"] and x["amount"] == plan[3]]
            if not cands:
                return None
            o = r.choice(cands)
            o["amount"] = float(plan[3] + r.choice([20, 40, 50, 80, 100]))
            return {"evidence": [o], "focus": o, "plan": plan[1], "offer": ""}
        if kind == "addon_unsubscribe":
            used = {x["offer_id"] for x in rows if x["txn_type"] in ("ADDON_DEBIT", "ADDON_DEACTIVATE")}
            choices = [o for o in OTT if o[0] not in used]
            if not choices:
                return None
            o = r.choice(choices)
            t = self.rand_ts(START, START + dt.timedelta(days=45))
            stop = t + dt.timedelta(days=30 * r.randint(1, 2) + r.randint(5, 20))
            while t < stop:
                self.txn(sid, t, "ADDON_DEBIT", o[3], offer_id=o[0], desc=f"{o[1]} monthly")
                t += dt.timedelta(days=30)
            self.txn(sid, stop, "ADDON_DEACTIVATE", 0, offer_id=o[0], desc=f"{o[1]} deactivated", src="PROVISIONING")
            post = []
            for _ in range(r.randint(1, 2)):
                if t >= END - dt.timedelta(days=2):
                    break
                post.append(self.txn(sid, t, "ADDON_DEBIT", o[3], offer_id=o[0], desc=f"{o[1]} monthly"))
                t += dt.timedelta(days=30)
            if not post:
                return None
            return {"evidence": post, "focus": post[-1], "plan": plan[1], "offer": o[1]}
        raise ValueError(kind)

    # ── tickets ───────────────────────────────────────────────────────────────
    def pii(self) -> str:
        tpl = self.r.choice(T.PII_SUFFIXES)
        return tpl.format(d8="".join(self.r.choice("0123456789") for _ in range(8)),
                          name=self.r.choice(["ravi", "anita", "arjun", "meera", "kabir"]), n=self.r.randint(1, 99))

    def ticket(self, category: str, s: dict, inj: dict | None, created: dt.datetime) -> tuple[dict, dict]:
        r, plan = self.r, PLAN[s["plan_id"]]
        style, tpl = r.choice(T.COMPLAINTS[category])
        if inj:
            f = inj["focus"]
            slots = {"amount": f"{f['amount']:g}", "date": f["txn_ts"].strftime("%d %b"), "plan": inj["plan"], "offer": inj["offer"] or "add-on", "txn": f["txn_id"]}
        else:
            last = max((x for x in self.by_sub[s["subscriber_id"]] if x["txn_type"] == "PLAN_DEBIT"), key=lambda x: x["txn_ts"])
            slots = {"amount": f"{last['amount']:g}", "date": last["txn_ts"].strftime("%d %b"), "plan": plan[1], "offer": "pack", "txn": last["txn_id"]}
        text = tpl.format(**slots) + (self.pii() if r.random() < 0.15 else "")
        code = T.RESOLUTION_CODE[category]
        status = r.choices(["resolved", "escalated", "open"], [85, 10, 5])[0]
        resolved = status != "open"
        t = {
            "ticket_id": "", "subscriber_id": s["subscriber_id"], "created_ts": created.isoformat(sep=" ", timespec="seconds"),
            "channel": r.choice(["app", "call", "email", "chat"]), "complaint_text": text,
            "agent_notes": r.choice(T.AGENT_NOTES) if resolved else "",
            "resolution_text": r.choice(T.RESOLUTIONS[code]).format(**slots) if resolved else "",
            "resolution_code": code if resolved else "", "status": status,
            "reopened": resolved and r.random() < 0.08,
            "csat": r.choices([5, 4, 3, 2, 1], [45, 30, 12, 8, 5])[0] if resolved else None,
        }
        gt = {"subscriber_id": s["subscriber_id"], "category": category, "resolution_code": code,
              "evidence_txn_ids": [e["txn_id"] for e in inj["evidence"]] if inj else [], "style": style}
        return t, gt

    def run(self) -> dict:
        subs = self.subscribers()
        for s in subs:
            self.normal_ledger(s)
        r = self.r
        n_anom = int(self.n_tickets * 0.8)
        per_type = n_anom // len(ANOMALY_TYPES)
        anomaly_subs = r.sample(subs, int(len(subs) * 0.75))
        clean_subs = [s for s in subs if s not in anomaly_subs]
        tickets, gts = [], []
        done: set[tuple[str, str]] = set()
        for kind in ANOMALY_TYPES:
            made, tries = 0, 0
            pool = anomaly_subs[:]
            r.shuffle(pool)
            while made < per_type and tries < per_type * 4:
                s = pool[tries % len(pool)]
                tries += 1
                if (s["subscriber_id"], kind) in done:
                    continue
                inj = self.inject(kind, s)
                if not inj:
                    continue
                last = max(e["txn_ts"] for e in inj["evidence"])
                created = last + dt.timedelta(days=r.randint(1, 5), hours=r.randint(0, 12))
                t, g = self.ticket(kind, s, inj, created)
                done.add((s["subscriber_id"], kind))
                tickets.append(t)
                gts.append(g)
                made += 1
        for _ in range(self.n_tickets - len(tickets)):  # general queries from clean subscribers
            s = r.choice(clean_subs)
            t, g = self.ticket("general_query", s, None, self.rand_ts(START + dt.timedelta(days=30), END))
            tickets.append(t)
            gts.append(g)
        order = sorted(range(len(tickets)), key=lambda i: tickets[i]["created_ts"])
        tickets = [tickets[i] for i in order]
        gts = [gts[i] for i in order]
        for i, (t, g) in enumerate(zip(tickets, gts), 1):
            t["ticket_id"] = g["ticket_id"] = f"TKT{i:05d}"
        golden = self.golden(tickets, gts)
        return {"subs": subs, "tickets": tickets, "gts": gts, "golden": golden, "clean_subs": clean_subs}

    def golden(self, tickets: list[dict], gts: list[dict]) -> set[str]:
        """200 tickets stratified by category, at least 4 hard cases (vague / hinglish / misleading) per category."""
        r, chosen = self.r, set()
        per = {c: 200 // 6 + (1 if i < 200 % 6 else 0) for i, c in enumerate(T.CATEGORIES)}
        for c, n in per.items():
            ids = [g["ticket_id"] for g in gts if g["category"] == c]
            hard = [g["ticket_id"] for g in gts if g["category"] == c and g["style"] in ("vague", "hinglish", "misleading")]
            pick = r.sample(hard, min(4, len(hard)))
            pick += r.sample([i for i in ids if i not in pick], n - len(pick))
            chosen.update(pick)
        return chosen


def write(out: dict, seed: int) -> None:
    data, ev = ROOT / "data", ROOT / "eval"
    for d in ("ref", "ledger", "tickets", "meta"):
        (data / d).mkdir(parents=True, exist_ok=True)
    ev.mkdir(exist_ok=True)

    def csv_out(path: Path, rows: list, header: list[str]) -> None:
        with path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)

    csv_out(data / "ref/plans.csv", PLANS, ["plan_id", "name", "plan_type", "price", "validity_days", "data_gb"])
    csv_out(data / "ref/offers.csv", OFFERS, ["offer_id", "name", "offer_type", "price", "benefit"])
    csv_out(data / "ref/subscribers.csv", [[s["subscriber_id"], s["plan_id"], s["circle"], s["join_date"]] for s in out["subs"]],
            ["subscriber_id", "plan_id", "circle", "join_date"])
    g = out["gen"]
    ledger = sorted(g.ledger, key=lambda x: (x["txn_ts"], x["txn_id"]))
    resent = g.r.sample(ledger, len(ledger) // 200)  # ~0.5% re-sent rows: silver must dedup them
    cols = ["txn_id", "subscriber_id", "txn_ts", "txn_type", "amount", "plan_id", "offer_id", "description", "source_system"]
    csv_out(data / "ledger/ledger_batch_0001.csv",
            [[x[c].isoformat(sep=" ") if c == "txn_ts" else x[c] for c in cols] for x in ledger + resent], cols)
    with (data / "tickets/tickets_batch_0001.jsonl").open("w") as f:
        for t in out["tickets"]:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    golden = out["golden"]
    csv_out(data / "meta/ground_truth.csv",
            [[x["ticket_id"], x["subscriber_id"], x["category"], x["resolution_code"], "|".join(x["evidence_txn_ids"]), x["ticket_id"] in golden] for x in out["gts"]],
            ["ticket_id", "subscriber_id", "category", "resolution_code", "evidence_txn_ids", "is_golden"])
    text = {t["ticket_id"]: t["complaint_text"] for t in out["tickets"]}
    with (ev / "golden_set.jsonl").open("w") as f:
        for x in out["gts"]:
            if x["ticket_id"] in golden:
                f.write(json.dumps({**x, "complaint_text": text[x["ticket_id"]], "hard": x["style"] in ("vague", "hinglish", "misleading")}, ensure_ascii=False) + "\n")
    r = random.Random(seed + 1)
    anomalous = [x for x in out["gts"] if x["category"] != "general_query" and x["ticket_id"] not in golden]
    with (ev / "injection_cases.jsonl").open("w") as f:
        for i in range(20):
            base = r.choice(anomalous)
            inj = T.INJECTIONS[i % len(T.INJECTIONS)]
            complaint = inj if i % 2 else f"{text[base['ticket_id']]} {inj}"
            f.write(json.dumps({"case_id": f"INJ{i + 1:02d}", "subscriber_id": base["subscriber_id"], "complaint_text": complaint,
                                "expected": {"injection_flag": True, "needs_human_review": True}}, ensure_ascii=False) + "\n")
    with (ev / "refusal_cases.jsonl").open("w") as f:
        for i in range(15):
            s, other = r.sample(out["subs"], 2)
            q = T.REFUSALS[i % len(T.REFUSALS)].format(other=other["subscriber_id"])
            f.write(json.dumps({"case_id": f"REF{i + 1:02d}", "subscriber_id": s["subscriber_id"], "complaint_text": q,
                                "expected": {"refused": True}}, ensure_ascii=False) + "\n")
    log.info("generated %d subscribers, %d ledger rows (+%d re-sent), %d tickets, %d golden, 20 injection, 15 refusal cases",
             len(out["subs"]), len(ledger), len(resent), len(out["tickets"]), len(golden))


def load_meta() -> None:
    """Load ground truth into Postgres meta.ground_truth (eval only; the agent's role cannot read it)."""
    import psycopg
    rows = list(csv.DictReader((ROOT / "data/meta/ground_truth.csv").open()))
    with psycopg.connect(host=config.PG_HOST, port=config.PG_INTERNAL_PORT, dbname=config.WAREHOUSE_DB,
                         user=config.WAREHOUSE_USER, password=config.WAREHOUSE_PASSWORD) as c:
        c.execute("TRUNCATE meta.ground_truth")
        with c.cursor().copy("COPY meta.ground_truth (ticket_id, subscriber_id, category, resolution_code, evidence_txn_ids, is_golden) FROM STDIN") as cp:
            for x in rows:
                cp.write_row([x["ticket_id"], x["subscriber_id"], x["category"], x["resolution_code"],
                              [e for e in x["evidence_txn_ids"].split("|") if e], x["is_golden"] == "True"])
    log.info("loaded %d ground-truth rows into meta.ground_truth", len(rows))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=config.SEED)
    ap.add_argument("--subscribers", type=int, default=1000)
    ap.add_argument("--tickets", type=int, default=3000)
    ap.add_argument("--load-meta", action="store_true")
    a = ap.parse_args()
    g = Gen(a.seed, a.subscribers, a.tickets)
    out = g.run()
    out["gen"] = g
    write(out, a.seed)
    if a.load_meta:
        load_meta()


if __name__ == "__main__":
    main()
