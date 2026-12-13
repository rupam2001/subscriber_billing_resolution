# Build Tracker: Billing Resolution Copilot (TRD v2)

Plan: `docs/PLAN.md` · TRD: `docs/TRD.md` · System map: http://localhost:8090

Status key: ⬜ todo · 🟨 in progress · ✅ done · ⛔ blocked · ➖ skipped

## Summary

| Phase | Status | Done-when check | Commit |
| --- | --- | --- | --- |
| V. System map viewer | ✅ | Architecture (local ↔ prod), DAGs (state + trigger), data (PG / Delta + history / ES / MLflow) at :8090 | |
| 0. Repo hygiene | 🟨 | git initialised, mypy + pytest configured | |
| 1. Skeleton | ✅ | `docker compose up -d` → all healthy; all UIs load; Spark smoke writes a Delta table | |
| 2. Lakehouse | ✅ | dag_01 + dag_02 green with no clicks; Delta history shows versions; re-run adds 0 dups | |
| 3. Retrieval | ✅ | Sample query returns sensible tickets with IDs; TF-IDF champion registered | |
| 4. Claude agent + MCP | 🟨 | Duplicate charge → `REFUND_DUPLICATE` with right txn IDs; tools work from Claude Code via MCP | |
| 5. Evaluation | ✅ | `eval/report.md` with metric, value, n for every row | |
| 6. Briefing | ✅ | DOCX + PPTX with citations; number check passes | |
| 7. Polish | ⬜ | runbook + decisions docs let another engineer run it | |
| 8. One-command hardening | ⬜ | `down -v && up -d` → green with no manual steps | |

---

## Phase V: System map viewer ✅
- [x] V.1 `viewer/architecture.py`: single spec (components, local → prod, edges, 6 DAGs, whitelisted data sources), **updated to TRD v2**
- [x] V.2 `viewer/server.py`: status probes (Postgres, ES, Kibana, Airflow, MLflow, Langfuse, API, UI, LLM provider, LM Studio), Airflow runs/task states, `POST` trigger (unpauses), data previews (Postgres, **Delta via delta-rs**, ES, MLflow), **Delta `DESCRIBE HISTORY`**
- [x] V.3 UI: Architecture (4 lanes, Local / Local→Prod / Production), Pipelines (lineage + task graphs + trigger + logs), Data explorer (+ Delta versions)
- [x] V.4 `viewer` service in Compose (:8090), `./lakehouse` mounted read-only
- [x] V.5 Verified Delta preview, filter and history against a temp table (then removed)
- [x] V.7 Code tab: Monaco (VS Code editor) read-only IDE with explorer, tabs, filter; task / map box → file with the function highlighted; deep links `#code/<path>@<symbol>` also used by the Streamlit panels
- [ ] V.6 Re-verify against the live stack after Phases 1–3 (green statuses, trigger works, real rows)

## Phase 0: Repo hygiene
- [x] P0.1 `git init` + first commit
- [x] P0.2 `.gitignore`, `.env.example` (update for v2 keys in P1.1b)
- [ ] P0.3 `pyproject.toml`: mypy (strict on `app/`), pytest, ruff
- [ ] P0.4 README stub with the one command + LLM provider note

## Phase 1: Skeleton
- [x] P1.1a `config.py`: v2 settings (providers, MODEL_FAST/MAIN, ceilings, Langfuse, lakehouse, Spark)
- [x] P1.1b `.env.example` updated for v2 (`ANTHROPIC_API_KEY`, `LLM_PROVIDER`, `MODEL_*`, ceilings, `LANGFUSE_*`, `EVAL_ON_BOOT`)
- [x] P1.2 `sql/init/`: DBs `warehouse`, `airflow`, `langfuse`; schemas `gold ref audit meta`; all tables; roles `copilot_ro`, `viewer_ro`
- [x] P1.3 `docker/airflow.Dockerfile`: Airflow 2.10 + Java 17 + pyspark 3.5 + delta-spark 3.2 (jars warmed) + libs; REST basic auth on
- [x] P1.4 `docker/mlflow.Dockerfile` (SQLite, `--serve-artifacts`)
- [x] P1.5 Langfuse v2 service (DB `langfuse`, init keys from env, :3030)
- [x] P1.6 `app/` + `ui/` Dockerfiles with stub `/health` (checks configured LLM provider) and stub page
- [x] P1.7 `docker-compose.yml`: all services, healthchecks, `depends_on: condition`, volumes (`pgdata`, `esdata`, `mlruns`, `hf-cache`), bind mounts, `extra_hosts`, `lite` profile
- [x] ~~P1.8~~ (replaced: `dag_01` is `@once` + paused-at-creation off; no bootstrap script) `scripts/bootstrap.py` v1: wait for Airflow, unpause DAGs
- [x] P1.9 `spark_jobs/common.py` + smoke job writing a `lakehouse/_smoke` Delta table
- [x] P1.10 `Makefile`: up, down, nuke, logs, ps, psql, mcp, eval, briefing, smoke
- [x] P1.11 ✔ Verify: all healthy; 8081 / 5601 / 5001 / 3030 / 8000/docs / 8501 / 8090 load

## Phase 2: Lakehouse
- [x] P2.1 `data_gen/templates.py`: 8–12 complaint templates per category (tones, Hinglish), 3–5 resolution templates per code
- [x] P2.2 `data_gen/generate.py`: plans/offers, 1k subscribers, ~60k ledger rows, 5 anomaly injections, ~3k tickets, ground truth, stratified golden set (≥ 20 hard cases), injection + refusal cases, seed, `--daily-batch`, `--paraphrase` (LLM adapter)
- [x] P2.3 `spark_jobs/bronze.py`: append with `ingested_at`, `source_file`
- [x] P2.4 `spark_jobs/silver.py`: cast, dedup, PII mask, `row_hash`, Delta MERGE (update only when hash differs)
- [x] P2.5 DQ checks → `meta.dq_results`; failure turns the task red
- [x] P2.6 `spark_jobs/gold.py`: features, Spark SQL rules ×5, IForest (0.03), `gold.subscriber_anomalies`, `meta.lineage`
- [x] P2.7 `spark_jobs/publish_serving.py`: gold → Postgres mirror; ledger 90d → ES
- [x] P2.8 `dag_01_ingest` (→ `silver_ready`), `dag_02_anomalies` (→ `gold_published`); `doc_md`, tags, one-line summaries
- [x] ~~P2.9~~ (replaced: `@once` dag_01 + `kibana-setup` one-shot) bootstrap v2: trigger dag_01 if lakehouse empty; Kibana data views
- [ ] P2.10 Tests: generator determinism, PII masking, idempotency
- [x] P2.11 ✔ Verify: green with no clicks; Delta versions in viewer; rerun adds 0 rows; rule recall logged

## Phase 3: Retrieval
- [x] P3.1 `curate_tickets` (gold Delta + PG mirror), `select_new_or_changed`, `embed_batch`, `upsert_es_kb`, `kb_stats` → `dag_03_build_kb` (→ `kb_ready`)
- [x] P3.2 ES mappings (keyword fields, BM25 text, 384-d cosine `dense_vector`)
- [x] P3.3 `app/retrieval.py`: BM25 + kNN (k=20), RRF (k=60), category filter ≥ 0.6, cross-encoder rerank, top 5 with ranks + ticket_id
- [x] P3.4 `pipelines/train_classifier.py` + `dag_04_train_classifier` (→ `champion_registered`)
- [ ] P3.5 Tests: RRF, rerank ordering
- [~] P3.6 (champion v1 in MLflow ✔; `make search` not added) ✔ Verify: `make search q="charged twice"` → duplicate-charge tickets with IDs; champion in MLflow

## Phase 4: Claude agent + MCP
- [x] P4.1 Read the Claude API docs (claude-api skill): model IDs, pricing table, tool use, prompt caching, structured output
- [x] P4.2 `app/tool_schemas.py` (written once) + `app/tools.py` (4 tools, ID regex, `copilot_ro`, row caps)
- [x] P4.3 `app/llm.py`: internal types; `ClaudeAdapter` (`llm_claude.py`) + one OpenAI-compatible adapter for OpenAI / Gemini / LM Studio (`llm_openai.py`); retries/backoff; cost meter; caching flag
- [x] P4.4 `app/pii.py` + injection screen (Haiku) + `<customer_complaint>` tags
- [x] P4.5 `app/classifier.py`: Haiku structured output; TF-IDF fallback from MLflow
- [x] P4.6 `app/agent.py`: loop with parallel tool calls, `is_error`, max 4 steps, token + cost ceilings, safe fallback
- [x] P4.7 `app/schemas.py`: `Suggestion` with `citations[{claim, ticket_id | txn_id}]`
- [x] P4.8 `app/guardrails.py`: citation checks, out-of-scope refusal, no evidence → `EXPLAIN_BILL`
- [x] P4.9 `app/audit.py` (`audit.requests`, `audit.tool_calls`) + Langfuse tracing
- [x] P4.10 `app/main.py`: `/suggest`, `/feedback`, `/health`
- [x] P4.11 `app/mcp_server.py` (FastMCP) + `make mcp` (Claude Code connect)
- [x] P4.12 `ui/app.py`: panels, examples, Accept/Edit/Reject, roles `cx_agent` / `supervisor` (audit view)
- [ ] P4.13 Tests: loop termination with a fake adapter, adapter conversions, guardrails; `make smoke`
- [~] P4.14 (✔ on local Gemma 12B: 2 golden cases right code + evidence, injection flagged → review, off-topic refused, other-subscriber refused, Langfuse traces arrive; ⏳ general query, MCP from Claude Code, Claude run needs `ANTHROPIC_API_KEY`) ✔ Verify: duplicate charge demo, injection flagged, general query → "no billing error found", MCP from Claude Code, Langfuse trace

## Phase 5: Evaluation
- [x] P5.1 `eval/golden_set.jsonl` (n=200), `eval/injection_cases.jsonl` (n=20), refusal cases (n=15), `eval/human_labels.csv` (n=30, hand-labelled)
- [x] P5.2 `pipelines/evaluate.py`: classifier (TF-IDF vs Haiku), retrieval 4-way ablation, tool use, resolution accuracy, citation accuracy, safety, ops
- [~] P5.3 (own LLM judge instead of DeepEval; calibration waits on hand labels) DeepEval faithfulness + relevancy (judge = Claude); judge calibration vs 30 labels
- [x] P5.4 `dag_05_evaluate` (manual; `EVAL_ON_BOOT`, `EVAL_SAMPLE`)
- [x] P5.5 MLflow `copilot-eval` params: `classifier_version`, `prompt_version`, `llm_model`, `retrieval_mode`
- [x] P5.6 `eval/report.md` (metric, value, n + 10 worst failures), `eval/history.md`
- [x] P5.7 (baseline = 2026-12-13 08:19 run) `eval/baseline.json` + `tests/test_eval_gate.py`
- [ ] P5.8 (needs paid Gemini or Claude: free tier has no Pro model) Haiku vs Sonnet rerun recorded
- [x] P5.9 (Gemini 2.5 Flash, sample 30: resolution 1.000, citation precision 0.879, injection 5/5, refusal 5/5, failures 0) ✔ Verify: report complete with n on every row

## Phase 6: Briefing
- [x] P6.1 `briefing/templates/briefing_template.docx`, `deck_template.pptx`
- [x] P6.2 `build_inputs` (KPIs computed in code from gold)
- [x] P6.3 Orchestrator (Sonnet) + per-category subagents (Haiku); single-agent variant for comparison
- [x] P6.4 Render DOCX + PPTX (KPI chart slide, citations appendix)
- [x] P6.5 `number_check` + `audit.briefings` draft → approved
- [x] P6.6 `dag_06_weekly_briefing` + `make briefing`
- [x] P6.7 (week 2026-11-23: 95 numbers checked, 0 unmatched; draft in audit.briefings) ✔ Verify: both files written, citations present, number check passes

## Phase 7: Polish
- [ ] P7.1 TF-IDF vs Haiku comparison write-up (F1 + cost)
- [ ] P7.2 Langfuse dashboard (cost, latency, cache hit rate); Kibana feedback acceptance panel
- [ ] P7.3 `docs/runbook.md` with 3 real failure entries; `docs/decisions.md` (incl. catalog-style grants)
- [ ] P7.4 Failure alert: failure rate > 5% over the last 50 requests → logged warning; bad-key outage simulation

## Phase 8: One-command hardening
- [ ] P8.1 Clean slate `docker compose down -v && docker compose up -d` → green
- [ ] P8.2 `lite` profile tested
- [ ] P8.3 README: URLs, ports, keys, RAM, LM Studio vs Claude, troubleshooting
- [ ] P8.4 Optional: run `spark_jobs/` on Databricks Free Edition (Unity Catalog schema)

---

## Decisions log

| Date | Decision | Reason |
| --- | --- | --- |
| 2026-12-12 | Built the system map viewer first (`viewer/`, :8090) | One place for architecture, DAG triggers and data |
| 2026-12-12 | Host ports: Airflow 8081, MLflow 5001, Langfuse 3030 | 8080 (another Airflow), 5000 (AirPlay), 3000/3001 taken on this machine |
| 2026-12-12 | Moved to TRD v2: Claude adapters, PySpark + Delta lakehouse, Postgres as serving mirror, MCP core, Langfuse, briefing, governance | Updated TRD |
| 2026-12-12 | dag_04 = TF-IDF only; dag_02 ends in `publish_serving`; dag_05 adds `eval_safety` + `eval_judge`; new `dag_06_weekly_briefing` | Resolves TRD v2 internal inconsistencies (see PLAN §1) |
| 2026-12-12 | Spark runs inside the Airflow image (local mode) | Fewest containers; tasks double as plain scripts |
| 2026-12-12 | Dev default `LLM_PROVIDER=local` (LM Studio); Claude for final eval/demo | User's LM Studio for free dev; TRD swap rule |
| 2026-12-12 | Eval and briefing DAGs not triggered on boot | Avoid unplanned API spend |
| 2026-12-13 | CX console = static web app (`ui/console/`) served by the API at :8501; Streamlit removed | A real agent workflow (queue → customer + ledger → suggestion with clickable sources → feedback) instead of a debug view; one container less on a tight VM; no build step |

## Open questions
- [ ] Anthropic API key (or Bedrock)? Dev on LM Studio, final on Claude: OK?
- [ ] Langfuse v2 (one container) instead of v3?
- [x] DeepEval or RAGAS? → neither: one structured LLM-judge call per answer (rate-limited keys)
- [x] Docker memory raised to ~11.7 GB (2026-12-12); still tight while the separate `airflowlearn` stack runs
- [ ] Judge calibration: hand-label `eval/human_labels.csv` (30 rows)

## Issues / notes
_(log blockers and surprises here as we go)_

## Build notes (Phases 1–4, 2026-12-12)
- Fixes found by running it: MLflow needs `sqlalchemy==2.0.36`; `F.nullif` → `when()`; HF cache needs its own writable volume per service; Langfuse healthcheck must use 127.0.0.1.
- Memory (Docker VM ≈ 8 GB): Spark JVMs were OOM-killed when dag_02 and dag_03 ran together. Fix: 1-slot `heavy` pool (Spark + embedding), driver 1 GB, `local[2]`, Airflow webserver 1 worker, MLflow 1 worker. Stack ≈ 4 GB idle.
- Verified: dag_01 → dag_02 + dag_03 → dag_04 all green with no clicks; second run: bronze 0 new rows, silver MERGE 0/0, KB 0 to embed. Rule recall 0.999 (n = 2400). TF-IDF macro F1 1.000 (n = 560, synthetic templates; real signal comes from the golden-set eval).
- LLM: `anthropic==2.20.0` (structured outputs, `fallbacks`); Airflow image picks it up on its next rebuild (Phase 5). Local model auto-detect uses LM Studio `/api/v0/models` (loaded model only).
- Local latency: 40–140 s per request on Gemma 12B (laptop); expect a few seconds on Claude.

## Build notes (Phase 5, 2026-12-12)
- Provider for now: **Gemini free tier** (key from the user's other project). Pro models have 0 free quota, `gemini-flash-latest` (3.8) 20 requests/day, `gemini-2.5-flash-lite` closed to new users → `MODEL_MAIN=gemini-2.5-flash`, `MODEL_FAST=gemini-flash-lite-latest`.
- Gemini 3 needs `thought_signature` echoed on tool calls (`ToolCall.extra`). 429s: adapter waits the provider's retry delay (≤ 90 s, 6 tries) and fails fast when a daily quota is gone.
- Eval on a sample (`EVAL_SAMPLE=30`: 30 golden stratified + 5 injection + 5 refusal ≈ 200 requests, ~11 min with rate-limit waits). Classifier and retrieval layers always run on all 200 (no LLM calls).
- Retrieval Recall@5/MRR@5 saturate at 1.000 on template data; added Precision@5 (hybrid+rerank 1.000 > hybrid 0.997 > BM25 0.995 > vector 0.992).
- Citation precision counts only cases with ground-truth evidence (general_query has none). A refused message with an injection attempt now still goes to human review.
- Off-topic gap: when the model screen fails, the answer is forced to human review (rules can't judge scope).
- Docker: host port 5432 is taken by `between-us-postgres` → `PG_PORT=5434`. A container whose port bind fails starts with **no network** ("Name or service not known"). Elasticsearch now `restart: unless-stopped` (OOM-killed twice while `airflowlearn` ran).
- Run 3 (accepted baseline): all targets met on n = 30 / 5 / 5. Run 2 lost 3 cases + 2 refusals to Google timeouts: the adapter had turned off SDK retries for connection errors too; now retried with backoff (tests added).
- Judge flagged 4/30 not grounded: 2 anomaly claims citing a similar ticket instead of the anomaly result, 1 invented "28-day validity", 1 judge error (it wasn't shown the subscriber ID; fixed).

## Build notes (Phase 6, 2026-12-13)
- `make briefing` (or `dag_06_weekly_briefing`, manual; `BRIEFING_WEEKLY=true` → Mondays) → `output/briefings/<week>/briefing_<week>.docx|.pptx` (gitignored), draft row in `audit.briefings`; approve with `python -m briefing.generate_briefing approve <id> <name>` (refused if the number check failed).
- Default week = last complete week before the latest rule detection (2026-11-23: 44 anomalies vs 73).
- Multi vs single agent (same inputs, Gemini): multi 5 calls, $0.0016, 23 citations; single 1 call, $0.0053, 11 citations; both pass the number check. **Kept multi**: twice the grounded citations at a third of the list cost; slower only because of Google 503 retries.
- The number check earned its keep: it caught "⁰₄79" for ₹479. Cause: `json.dumps` escaped ₹ as `\u20b9` in model input; fixed with `ensure_ascii=False` everywhere a model reads JSON (agent tool results, judge, briefing).
- Fixed on the way: `output_schema()` stripped fields named `title`; 5xx "model overloaded" now retried; feedback acceptance rate only reported from 20 responses up; `copilot_ro` can't read feedback, so the briefing reads only its counts via the pipeline role.

## Build notes (CX console, 2026-12-13)
- http://localhost:8501 → `/console/`. Queue = 18 golden tickets (3 per category, ledger read as of each ticket's time) + 1 injection + 1 out-of-scope; "+ New ticket" adds your own.
- Right panel: plan, anomaly flags, last-30-day ledger (flagged rows red, cited rows blue; amounts by type: charges, credits, benefits). Clicking a source chip scrolls to that ledger row or similar ticket.
- Accept / Edit (your version saved) / Reject (optional reason) → `/feedback`. Status kept in the browser (localStorage).
- Supervisor view adds retrieval scores, model, tokens, cost, Langfuse trace link, raw JSON and `</>` links into the viewer's Code tab (now highlights JS functions too).
- Browser-tested: TKT00025 → APPLY_OFFER_CREDIT citing T0047904 (row highlighted), Accept saved; INJ01 shows the manipulation warning. No JS errors.
- Request flow card (under each suggestion): **Flow** graph (parallel screen + classify, retrieval, the model ⇄ tools loop with each tool's arguments and rows, answer, guardrails, audit; click any box for inputs/outputs, e.g. the ledger rows a tool returned), **Timeline** waterfall (real start/duration per step, tokens per model turn, shows where time goes, e.g. a slow or rate-limited model call), **Steps** list (with code links). Live skeleton animates while the request runs. Backed by a new `timeline` field in the `/suggest` response (`app/agent.py` `Timeline`), plus `complaint_masked`.
- Step-through debugger on the flow card (🐞 Step through): replays the recorded request one step at a time. ◀ Back / Step ▶ / ⏮ / ⏭, Play with slow/normal/fast, keyboard ← → Home End Space Esc, clickable progress dots. Current step's inputs/result show inline under it; works in Flow and Timeline (red time cursor). "always" opens every new suggestion in step mode.
