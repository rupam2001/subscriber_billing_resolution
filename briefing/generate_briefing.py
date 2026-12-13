"""Weekly billing-quality briefing → DOCX + PPTX (TRD §6b).

    python -m briefing.generate_briefing inputs [--week 2026-11-23]   # KPIs computed in code from gold (no LLM)
    python -m briefing.generate_briefing write [--mode multi|single]  # narrative: orchestrator + one subagent per category
    python -m briefing.generate_briefing check                        # every number in the text must come from the inputs
    python -m briefing.generate_briefing render                       # fill the DOCX + PPTX templates
    python -m briefing.generate_briefing save                         # audit.briefings row, status = draft
    python -m briefing.generate_briefing all                          # the five steps above
    python -m briefing.generate_briefing approve <briefing_id> <name> # human review point: draft → approved
    python -m briefing.generate_briefing compare                      # multi vs single agent on the same inputs

Numbers are never produced by the model: code computes them, the model may only quote them, and `check` proves it.
"""
import json
import logging
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel

import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("briefing")

WORK = Path(config.DATA_DIR) / "_work/briefing"
OUT = config.REPO / "output/briefings"
TEMPLATES = Path(__file__).parent / "templates"
PROMPTS = config.REPO / "app/prompts" / config.PROMPT_VERSION
LABELS = {"duplicate_charge": "Duplicate charges", "offer_not_applied": "Offers not applied", "missing_credit": "Missing credits",
          "wrong_plan_charge": "Wrong plan charges", "addon_unsubscribe": "Charged after add-on unsubscribe"}
ID_RE = re.compile(r"^(TKT\d+|T\d+)$")


# ── schemas the model fills ─────────────────────────────────────────────────
class Citation(BaseModel):
    claim: str
    source_id: str


class Section(BaseModel):
    category: str
    headline: str
    summary: str
    drivers: list[str]
    actions: list[str]
    citations: list[Citation]


class Outline(BaseModel):
    title: str
    executive_summary: str
    highlights: list[str]
    next_steps: list[str]


class SingleBriefing(Outline):
    sections: list[Section]


# ── helpers ─────────────────────────────────────────────────────────────────
def week_dir(week: str) -> Path:
    return WORK / week


def current_week() -> str:
    return json.loads((WORK / "current.json").read_text())["week"]


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str))


def pct_change(now: int, before: int) -> float | None:
    return None if before == 0 else round((now - before) / before * 100, 1)


# ── 1. inputs: every number computed here ───────────────────────────────────
def inputs(week: str | None = None) -> str:
    from app.db import pg_ro
    with pg_ro() as conn:
        if week is None:   # last complete week: the one before the week of the latest rule-based detection
            latest = conn.execute("SELECT max(detected_ts)::date FROM gold.subscriber_anomalies WHERE method = 'rule'").fetchone()[0]
            week = str(latest - timedelta(days=latest.weekday() + 7))
        start = date.fromisoformat(week)
        start -= timedelta(days=start.weekday())   # Monday
        week = str(start)
        prev, end = start - timedelta(days=7), start + timedelta(days=7)

        def count(lo, hi, method="rule"):
            return dict(conn.execute("""SELECT anomaly_type, count(*) FROM gold.subscriber_anomalies
                                        WHERE method = %s AND detected_ts >= %s AND detected_ts < %s GROUP BY 1""",
                                     (method, lo, hi)).fetchall())
        now_c, prev_c = count(start, end), count(prev, start)
        unusual_now, unusual_prev = sum(count(start, end, "iforest").values()), sum(count(prev, start, "iforest").values())

        categories = []
        for cat, label in LABELS.items():
            plans = conn.execute("""SELECT s.plan_id, count(*) FROM gold.subscriber_anomalies a
                                    JOIN gold.subscribers s USING (subscriber_id)
                                    WHERE a.method = 'rule' AND a.anomaly_type = %s AND a.detected_ts >= %s AND a.detected_ts < %s
                                    GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 3""", (cat, start, end)).fetchall()
            flagged = conn.execute("""SELECT subscriber_id, txn_ids, detected_ts::date FROM gold.subscriber_anomalies
                                      WHERE method = 'rule' AND anomaly_type = %s AND detected_ts >= %s AND detected_ts < %s
                                      ORDER BY detected_ts, subscriber_id LIMIT 8""", (cat, start, end)).fetchall()
            # resolved tickets of the subscribers flagged this week (the KB has no ticket dates), up to 20
            tickets = conn.execute("""SELECT DISTINCT ON (k.ticket_id) k.ticket_id, k.plan_type, k.complaint_text, k.resolution_text
                                      FROM gold.kb_tickets k JOIN gold.subscriber_anomalies a USING (subscriber_id)
                                      WHERE k.category = %s AND a.anomaly_type = %s AND a.detected_ts >= %s AND a.detected_ts < %s
                                      ORDER BY k.ticket_id LIMIT 20""", (cat, cat, start, end)).fetchall()
            n, p = now_c.get(cat, 0), prev_c.get(cat, 0)
            categories.append({
                "category": cat, "label": label, "this_week": n, "last_week": p, "change": n - p,
                "change_pct": pct_change(n, p),
                "top_plans": [{"plan_id": pl, "anomalies": c} for pl, c in plans],
                "flagged": [{"subscriber_id": s, "txn_ids": list(t), "date": str(d)} for s, t, d in flagged],
                "tickets": [{"ticket_id": t, "plan_type": pt, "complaint": c[:180], "resolution": r[:180]} for t, pt, c, r in tickets],
            })
    # counts only, via the pipeline's connection: copilot_ro (agent tools) is deliberately not granted feedback
    from app.db import pg_writer
    with pg_writer() as conn:
        fb = dict(conn.execute("SELECT agent_action, count(*) FROM gold.copilot_feedback GROUP BY 1").fetchall())
    n_fb = sum(fb.values())
    total_now, total_prev = sum(c["this_week"] for c in categories), sum(c["last_week"] for c in categories)
    data = {
        "week": week, "week_start": str(start), "week_end": str(end - timedelta(days=1)),
        "totals": {"anomalies_this_week": total_now, "anomalies_last_week": total_prev, "change": total_now - total_prev,
                   "change_pct": pct_change(total_now, total_prev),
                   "unusual_spend_patterns_this_week": unusual_now, "unusual_spend_patterns_last_week": unusual_prev,
                   "copilot_feedback": {"responses": n_fb, "accepted": fb.get("accepted", 0), "edited": fb.get("edited", 0),
                                        "rejected": fb.get("rejected", 0),
                                        # a rate from a handful of clicks misleads leaders: report it from 20 responses up
                                        "acceptance_rate_pct": round(fb.get("accepted", 0) / n_fb * 100, 1) if n_fb >= 20 else None,
                                        "note": None if n_fb >= 20 else "too few responses to report an acceptance rate"}},
        "categories": categories,
    }
    save_json(week_dir(week) / "inputs.json", data)
    save_json(WORK / "current.json", {"week": week})
    log.info("inputs for week %s: %d anomalies (last week %d), %d categories", week, total_now, total_prev, len(categories))
    return week


# ── 2. narrative ────────────────────────────────────────────────────────────
def call(tier: str, prompt_file: str, payload: dict, model_cls: type[BaseModel], stats: dict) -> BaseModel:
    from app import llm
    from app.schemas import output_schema
    t0 = time.perf_counter()
    # ensure_ascii=False: the model must see ₹479, not \u20b9479 (escaped symbols came back garbled)
    r = llm.chat(tier, (PROMPTS / prompt_file).read_text(), [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                 schema=output_schema(model_cls), max_tokens=4000, effort="medium")
    stats["calls"] += 1
    stats["input_tokens"] += r.usage.input_tokens + r.usage.cached_tokens
    stats["output_tokens"] += r.usage.output_tokens
    stats["cost_usd"] = round(stats["cost_usd"] + r.usage.cost_usd, 6)
    stats["models"] = sorted(set(stats["models"]) | {r.model})
    stats["llm_seconds"] = round(stats["llm_seconds"] + time.perf_counter() - t0, 1)
    return model_cls.model_validate(llm.parse_json(r.text))


def write(mode: str = "multi", primary: bool = True) -> None:
    """primary=False (compare) leaves narrative.json, the one that gets rendered, untouched."""
    from concurrent.futures import ThreadPoolExecutor
    week = current_week()
    data = json.loads((week_dir(week) / "inputs.json").read_text())
    stats = {"mode": mode, "calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "models": [], "llm_seconds": 0.0}
    t0 = time.perf_counter()
    active = [c for c in data["categories"] if c["this_week"] or c["last_week"]]
    if mode == "single":
        b = call("main", "briefing_single.md", {"week_start": data["week_start"], "week_end": data["week_end"],
                                                "totals": data["totals"], "categories": active}, SingleBriefing, stats)
        outline, sections = Outline(**b.model_dump(exclude={"sections"})), b.sections
    else:
        # subagents: each sees only its own category's slice (context isolation); fast tier, run in parallel
        def sub(c):
            return call("fast", "briefing_subagent.md", {"week_start": data["week_start"], "week_end": data["week_end"], **c}, Section, stats)
        with ThreadPoolExecutor(max_workers=3) as pool:
            sections = list(pool.map(sub, active))
        outline = call("main", "briefing_orchestrator.md",
                       {"week_start": data["week_start"], "week_end": data["week_end"], "totals": data["totals"],
                        "category_counts": [{k: c[k] for k in ("label", "this_week", "last_week", "change", "change_pct")} for c in active],
                        "sections": [s.model_dump(exclude={"citations"}) for s in sections]}, Outline, stats)
    # keep only citations whose ID is in that category's data; the rest are reported, not rendered
    problems = []
    for s, c in zip(sections, active):
        s.category = c["category"]
        known = {t["ticket_id"] for t in c["tickets"]} | {x for f in c["flagged"] for x in f["txn_ids"]} \
            | set(re.findall(r"\b(?:TKT|T)\d+\b", json.dumps(c["tickets"])))   # IDs quoted inside ticket texts count
        bad = [x.source_id for x in s.citations if x.source_id not in known or not ID_RE.match(x.source_id)]
        problems += [f"{c['category']}: dropped unknown citation {b}" for b in bad]
        s.citations = [x for x in s.citations if x.source_id not in bad]
    stats["wall_seconds"] = round(time.perf_counter() - t0, 1)
    stats["citation_problems"] = problems
    save_json(week_dir(week) / f"narrative_{mode}.json",
              {"outline": outline.model_dump(), "sections": [s.model_dump() for s in sections], "stats": stats})
    if primary:
        save_json(week_dir(week) / "narrative.json", {"outline": outline.model_dump(), "sections": [s.model_dump() for s in sections], "stats": stats})
    log.info("narrative (%s): %d sections, %d calls, %.1fs, $%.4f, %d citation problems",
             mode, len(sections), stats["calls"], stats["wall_seconds"], stats["cost_usd"], len(problems))


# ── 3. number check ─────────────────────────────────────────────────────────
# 1,299 / 44.4 / -29; a comma counts only as a thousands separator ("45, down" → 45)
NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d])")


def numbers_in(value) -> set[float]:
    """Every number in a JSON value: numeric fields and numbers inside strings (dates, plan names, amounts)."""
    out: set[float] = set()
    if isinstance(value, bool) or value is None:
        return out
    if isinstance(value, (int, float)):
        out |= {float(value), abs(float(value))}
    elif isinstance(value, str):
        for m in NUM_RE.findall(value):
            try:
                f = float(m.replace(",", "").replace("−", "-"))
                out |= {f, abs(f)}
            except ValueError:
                pass
    elif isinstance(value, dict):
        for v in value.values():
            out |= numbers_in(v)
    elif isinstance(value, list):
        for v in value:
            out |= numbers_in(v)
    return out


def narrative_texts(nar: dict) -> list[tuple[str, str]]:
    o = nar["outline"]
    texts = [("title", o["title"]), ("executive_summary", o["executive_summary"])]
    texts += [("highlight", h) for h in o["highlights"]] + [("next_step", s) for s in o["next_steps"]]
    for s in nar["sections"]:
        texts += [(f"{s['category']}.headline", s["headline"]), (f"{s['category']}.summary", s["summary"])]
        texts += [(f"{s['category']}.driver", d) for d in s["drivers"]] + [(f"{s['category']}.action", a) for a in s["actions"]]
        texts += [(f"{s['category']}.citation", c["claim"]) for c in s["citations"]]
    return texts


def number_check(data: dict, nar: dict) -> dict:
    """Pass = every number the model wrote appears in the inputs. Small counting words (≤ 10) are ignored:
    "top 3 plans" should not fail the check. IDs (T0012345, TKT00025, S0123) are skipped by the regex."""
    allowed = numbers_in(data)
    unmatched = []
    for where, text in narrative_texts(nar):
        for m in NUM_RE.findall(text):
            try:
                v = abs(float(m.replace(",", "").replace("−", "-")))
            except ValueError:
                continue
            if v <= 10 and v == int(v):
                continue
            if not any(abs(v - a) < 1e-9 for a in allowed):
                unmatched.append({"where": where, "number": m, "text": text[:200]})
    return {"passed": not unmatched, "numbers_checked": sum(len(NUM_RE.findall(t)) for _, t in narrative_texts(nar)),
            "unmatched": unmatched}


def check() -> dict:
    week = current_week()
    data = json.loads((week_dir(week) / "inputs.json").read_text())
    nar = json.loads((week_dir(week) / "narrative.json").read_text())
    res = number_check(data, nar)
    save_json(week_dir(week) / "number_check.json", res)
    log.info("number check %s: %d numbers, %d not in the source data %s", "PASSED" if res["passed"] else "FAILED",
             res["numbers_checked"], len(res["unmatched"]), [u["number"] for u in res["unmatched"]][:10])
    return res


# ── 4. render DOCX + PPTX ───────────────────────────────────────────────────
def fmt_change(c: dict) -> str:
    sign = "+" if c["change"] > 0 else ""
    return f"{sign}{c['change']}" + (f" ({sign}{c['change_pct']}%)" if c["change_pct"] is not None else "")


def numbered_citations(nar: dict) -> tuple[dict, list]:
    """Global citation numbers [1], [2]… in section order; the appendix lists them."""
    refs, table = {}, []
    for s in nar["sections"]:
        for c in s["citations"]:
            key = (s["category"], c["source_id"], c["claim"])
            if key not in refs:
                refs[key] = len(table) + 1
                table.append({"n": refs[key], "category": s["category"], **c})
    return refs, table


def render_docx(path: Path, data: dict, nar: dict, chk: dict) -> None:
    from docx import Document
    doc = Document(TEMPLATES / "briefing_template.docx")
    o, refs_table = nar["outline"], numbered_citations(nar)
    refs, table = refs_table
    doc.add_paragraph(o["title"], style="Title")
    st = nar["stats"]
    doc.add_paragraph(f"Week {data['week_start']} to {data['week_end']} · DRAFT for review · narrative by "
                      f"{', '.join(st['models'])} ({st['mode']}-agent) · prompt {config.PROMPT_VERSION}", style="Subtitle")
    doc.add_heading("Executive summary", level=1)
    doc.add_paragraph(o["executive_summary"])
    for h in o["highlights"]:
        doc.add_paragraph(h, style="List Bullet")

    doc.add_heading("Anomalies this week", level=1)
    t = doc.add_table(rows=1, cols=4)
    t.style = "Table Grid"
    for cell, h in zip(t.rows[0].cells, ("Category", "This week", "Last week", "Change")):
        cell.text = h
        cell.paragraphs[0].runs[0].bold = True
    by_cat = {c["category"]: c for c in data["categories"]}
    for c in data["categories"]:
        row = t.add_row().cells
        row[0].text, row[1].text, row[2].text, row[3].text = c["label"], str(c["this_week"]), str(c["last_week"]), fmt_change(c)
    tot = data["totals"]
    row = t.add_row().cells
    row[0].text, row[1].text, row[2].text = "Total", str(tot["anomalies_this_week"]), str(tot["anomalies_last_week"])
    row[3].text = fmt_change({"change": tot["change"], "change_pct": tot["change_pct"]})
    fb = tot["copilot_feedback"]
    doc.add_paragraph(f"Unusual spend patterns (Isolation Forest): {tot['unusual_spend_patterns_this_week']} this week, "
                      f"{tot['unusual_spend_patterns_last_week']} last week. Copilot feedback to date: {fb['responses']} response{'s' if fb['responses'] != 1 else ''}"
                      + (f", {fb['acceptance_rate_pct']}% accepted as suggested." if fb["acceptance_rate_pct"] is not None
                         else " (too few to report an acceptance rate)."))

    for s in nar["sections"]:
        c = by_cat[s["category"]]
        doc.add_heading(f"{c['label']}: {c['this_week']} this week, {fmt_change(c)}", level=1)
        p = doc.add_paragraph()
        p.add_run(s["headline"]).bold = True
        cites = " ".join(f"[{refs[(s['category'], x['source_id'], x['claim'])]}]" for x in s["citations"])
        doc.add_paragraph(s["summary"] + (f" {cites}" if cites else ""))
        if c["top_plans"]:
            doc.add_paragraph("Most affected plans: " + ", ".join(f"{p_['plan_id']} ({p_['anomalies']})" for p_ in c["top_plans"]))
        doc.add_heading("Likely drivers", level=2)
        for d in s["drivers"]:
            doc.add_paragraph(d, style="List Bullet")
        doc.add_heading("Actions", level=2)
        for a in s["actions"]:
            doc.add_paragraph(a, style="List Bullet")

    doc.add_heading("Next steps", level=1)
    for s in o["next_steps"]:
        doc.add_paragraph(s, style="List Number")

    doc.add_heading("Appendix A: citations", level=1)
    ct = doc.add_table(rows=1, cols=4)
    ct.style = "Table Grid"
    for cell, h in zip(ct.rows[0].cells, ("#", "Source", "Type", "Claim")):
        cell.text = h
        cell.paragraphs[0].runs[0].bold = True
    for r in table:
        row = ct.add_row().cells
        row[0].text, row[1].text = str(r["n"]), r["source_id"]
        row[2].text = "support ticket" if r["source_id"].startswith("TKT") else "ledger transaction"
        row[3].text = r["claim"]
    doc.add_heading("Appendix B: number check", level=1)
    doc.add_paragraph(f"{'PASSED' if chk['passed'] else 'FAILED'}: {chk['numbers_checked']} numbers in the narrative, "
                      f"{len(chk['unmatched'])} not found in the source data." +
                      ("" if chk["passed"] else " Unmatched: " + ", ".join(f"{u['number']} ({u['where']})" for u in chk["unmatched"])))
    doc.save(path)


def render_pptx(path: Path, data: dict, nar: dict, chk: dict) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.util import Inches, Pt

    prs = Presentation(TEMPLATES / "deck_template.pptx")
    W = prs.slide_width
    o = nar["outline"]
    refs, _ = numbered_citations(nar)

    def bullets(frame, items, size=16):
        frame.clear()
        for i, text in enumerate(items):
            p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            p.text, p.font.size = text, Pt(size)

    def new_slide(layout: int):
        """The default layouts are 4:3; stretch their placeholders across the 16:9 slide."""
        slide = prs.slides.add_slide(prs.slide_layouts[layout])
        for ph in slide.placeholders:
            ph.left, ph.width = Inches(0.6), W - Inches(1.2)
            if layout == 1 and ph.placeholder_format.idx == 1:   # body: full height under the title
                ph.top, ph.height = Inches(1.5), prs.slide_height - Inches(2.2)
            if layout in (1, 5) and ph.placeholder_format.idx == 0:
                ph.top, ph.height = Inches(0.35), Inches(1.0)
        return slide

    def footer(slide, text):
        tb = slide.shapes.add_textbox(Inches(0.5), prs.slide_height - Inches(0.5), W - Inches(1), Inches(0.3))
        tb.text_frame.text = text
        tb.text_frame.paragraphs[0].font.size = Pt(10)
        tb.text_frame.paragraphs[0].font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    s = new_slide(0)
    s.shapes.title.text = o["title"]
    s.placeholders[1].text = f"Week {data['week_start']} to {data['week_end']} · DRAFT for review"

    s = new_slide(1)
    s.shapes.title.text = "Executive summary"
    bullets(s.placeholders[1].text_frame, [o["executive_summary"]] + o["highlights"], 16)

    s = new_slide(5)
    tot = data["totals"]
    s.shapes.title.text = f"Anomalies: {tot['anomalies_this_week']} this week vs {tot['anomalies_last_week']} last week"
    cd = CategoryChartData()
    cd.categories = [c["label"] for c in data["categories"]]
    cd.add_series("Last week", [c["last_week"] for c in data["categories"]])
    cd.add_series("This week", [c["this_week"] for c in data["categories"]])
    chart = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.7), Inches(1.6), W - Inches(1.4), Inches(4.9), cd).chart
    chart.has_legend, chart.legend.position, chart.legend.include_in_layout = True, XL_LEGEND_POSITION.TOP, False
    plot = chart.plots[0]
    plot.has_data_labels = True
    plot.data_labels.font.size = Pt(12)
    for series, rgb in zip(plot.series, (RGBColor(0xAA, 0xB3, 0xBF), RGBColor(0x0D, 0x94, 0x88))):
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = rgb
    chart.category_axis.tick_labels.font.size = Pt(12)
    footer(s, f"Counts computed in code from gold.subscriber_anomalies (rule-based detections). "
              f"Unusual spend patterns: {tot['unusual_spend_patterns_this_week']} this week.")

    by_cat = {c["category"]: c for c in data["categories"]}
    for sec in nar["sections"]:
        c = by_cat[sec["category"]]
        s = new_slide(1)
        s.shapes.title.text = f"{c['label']}: {c['this_week']} this week, {fmt_change(c)}"
        s.shapes.title.text_frame.paragraphs[0].font.size = Pt(30)
        items = [sec["headline"]] + [f"Driver: {d}" for d in sec["drivers"]] + [f"Action: {a}" for a in sec["actions"]]
        bullets(s.placeholders[1].text_frame, items, 15)
        cites = ", ".join(f"[{refs[(sec['category'], x['source_id'], x['claim'])]}] {x['source_id']}" for x in sec["citations"][:6])
        footer(s, ("Sources: " + cites) if cites else "No ticket or transaction citations for this section.")

    s = new_slide(1)
    s.shapes.title.text = "Next steps"
    bullets(s.placeholders[1].text_frame, o["next_steps"], 18)
    footer(s, f"Number check {'passed' if chk['passed'] else 'FAILED'}: {chk['numbers_checked']} numbers verified against "
              f"the source data. Full citations in the DOCX appendix.")
    prs.save(path)


def render() -> tuple[Path, Path]:
    week = current_week()
    data = json.loads((week_dir(week) / "inputs.json").read_text())
    nar = json.loads((week_dir(week) / "narrative.json").read_text())
    chk = json.loads((week_dir(week) / "number_check.json").read_text())
    out = OUT / week
    out.mkdir(parents=True, exist_ok=True)
    docx, pptx = out / f"briefing_{week}.docx", out / f"briefing_{week}.pptx"
    render_docx(docx, data, nar, chk)
    render_pptx(pptx, data, nar, chk)
    log.info("wrote %s and %s", docx.relative_to(config.REPO), pptx.relative_to(config.REPO))
    return docx, pptx


# ── 5. audit + human review ─────────────────────────────────────────────────
def save() -> str:
    from app.db import pg_writer
    week = current_week()
    chk = json.loads((week_dir(week) / "number_check.json").read_text())
    briefing_id = f"brf-{week}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    rel = lambda p: str((OUT / week / p).relative_to(config.REPO))
    with pg_writer() as conn:
        conn.execute("""INSERT INTO audit.briefings (briefing_id, week, status, docx_path, pptx_path, number_check_passed)
                        VALUES (%s, %s, 'draft', %s, %s, %s)""",
                     (briefing_id, week, rel(f"briefing_{week}.docx"), rel(f"briefing_{week}.pptx"), chk["passed"]))
    log.info("audit.briefings: %s saved as draft (number check %s). Approve with: "
             "python -m briefing.generate_briefing approve %s <your name>", briefing_id, "passed" if chk["passed"] else "FAILED", briefing_id)
    return briefing_id


def approve(briefing_id: str, by: str) -> None:
    from app.db import pg_writer
    with pg_writer() as conn:
        row = conn.execute("SELECT status, number_check_passed FROM audit.briefings WHERE briefing_id = %s", (briefing_id,)).fetchone()
        if row is None:
            sys.exit(f"no briefing {briefing_id}")
        if not row[1]:
            sys.exit(f"{briefing_id} failed the number check: fix and regenerate before approving")
        conn.execute("UPDATE audit.briefings SET status = 'approved', approved_by = %s WHERE briefing_id = %s", (by, briefing_id))
    log.info("%s approved by %s", briefing_id, by)


# ── multi vs single agent ───────────────────────────────────────────────────
def compare() -> None:
    week = current_week()
    data = json.loads((week_dir(week) / "inputs.json").read_text())
    rows = []
    for mode in ("multi", "single"):
        write(mode, primary=False)
        nar = json.loads((week_dir(week) / f"narrative_{mode}.json").read_text())
        chk = number_check(data, nar)
        st = nar["stats"]
        rows.append(f"| {mode} | {st['calls']} | {st['input_tokens']} | {st['output_tokens']} | {st['cost_usd']:.4f} | "
                    f"{st['wall_seconds']} | {'pass' if chk['passed'] else 'FAIL (' + str(len(chk['unmatched'])) + ')'} | "
                    f"{sum(len(s['citations']) for s in nar['sections'])} | {len(st['citation_problems'])} |")
    md = (f"# Briefing: multi-agent vs single-agent (week {week})\n\n"
          "| Mode | LLM calls | Input tokens | Output tokens | Cost USD (list) | Wall s | Number check | Citations kept | Citations dropped |\n"
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n" + "\n".join(rows) + "\n")
    (week_dir(week) / "comparison.md").write_text(md)
    print(md)


if __name__ == "__main__":
    args = sys.argv[1:] or ["all"]
    cmd = args[0]
    opt = lambda name, default=None: args[args.index(name) + 1] if name in args else default
    if cmd == "inputs":
        inputs(opt("--week"))
    elif cmd == "write":
        write(opt("--mode", "multi"))
    elif cmd == "check":
        check()
    elif cmd == "render":
        render()
    elif cmd == "save":
        save()
    elif cmd == "all":
        inputs(opt("--week"))
        write(opt("--mode", "multi"))
        check()
        render()
        save()
    elif cmd == "approve":
        approve(args[1], " ".join(args[2:]) or "reviewer")
    elif cmd == "compare":
        compare()
    else:
        sys.exit(__doc__)
