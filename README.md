# Billing Resolution Copilot

A telecom billing-support copilot, built end to end and runnable with one command.

A customer says *"I was charged twice for my recharge."* The copilot checks the customer's ledger and anomaly flags with read-only tools, finds similar resolved tickets, and suggests a fix with **cited sources**. A human agent then accepts, edits or rejects it. Nothing is applied automatically.

Behind it is a small data platform: synthetic telecom data → bronze/silver/gold Delta tables → anomaly detection → a searchable knowledge base. It also has an evaluation harness and a weekly briefing generator.

```
docker compose up -d
```

Then open **http://localhost:8501** (the CX agent console).

## What's inside

| Part | What it does |
| --- | --- |
| **CX agent console** (`ui/console/`) | Ticket queue → customer, plan, anomaly flags and ledger → suggested resolution with clickable sources → Accept / Edit / Reject. A supervisor view adds tokens, cost and trace links. |
| **Request flow + step-through debugger** | For every suggestion: a graph of what ran (parallel steps, the model ⇄ tools loop, each tool's arguments and results), a timeline waterfall, and a debugger-style replay (◀ Step ▶, keyboard shortcuts, auto-play). |
| **Copilot API** (`app/`) | FastAPI. PII masking → injection and scope screen → classify → hybrid retrieval → bounded tool loop → output validation → guardrails → audit. Also an MCP server. |
| **Lakehouse pipelines** (`dags/`, `spark_jobs/`) | Airflow + PySpark + Delta Lake: ingest, data-quality checks, anomaly rules + Isolation Forest, knowledge-base build, classifier training. |
| **Evaluation** (`pipelines/evaluate.py`, `eval/`) | Golden set, retrieval and classifier metrics, end-to-end agent run, LLM judge, injection and refusal sets, regression gate against a saved baseline. |
| **Weekly briefing** (`briefing/`) | Orchestrator + sub-agents write a DOCX and a PPTX from the data. Every number is checked against the source and every claim is cited. |
| **System map** (`viewer/`, :8090) | Architecture (local stack ↔ production equivalents), live DAG state with trigger buttons, data explorer (Postgres, Delta with version history, Elasticsearch, MLflow), and a read-only code browser. |

## Quick start

**Requirements:** Docker with about 8 GB of memory available. An API key for an LLM provider, or a local model in LM Studio.

```bash
cp .env.example .env        # optional: every value has a default
# pick a provider in .env (see "LLM providers" below), then:
docker compose up -d
docker compose ps           # wait until services are healthy (first start builds images)
```

The pipelines run on their own: `dag_01_ingest` and `dag_02_anomalies` generate the data and build the gold tables, `dag_03` builds the knowledge base and `dag_04` trains the classifier. You can watch and trigger them at http://localhost:8090.

### Where to look

| URL | What |
| --- | --- |
| http://localhost:8501 | **CX agent console** (start here) |
| http://localhost:8090 | System map: architecture, DAGs, data, code |
| http://localhost:8000/docs | Copilot API (OpenAPI) |
| http://localhost:8081 | Airflow (`admin` / `admin`) |
| http://localhost:5001 | MLflow (classifier registry, eval runs) |
| http://localhost:3030 | Langfuse (traces, token use, cost) |
| http://localhost:5601 | Kibana (`docker compose up -d kibana`; stopped to save memory on small machines) |

All host ports can be changed in `.env` (`API_PORT`, `UI_PORT`, `PG_PORT`, …). If Postgres on 5432 clashes with another install, set `PG_PORT=5434`.

## LLM providers

Set `LLM_PROVIDER` in `.env`:

| Value | Needs | Notes |
| --- | --- | --- |
| `gemini` | `GEMINI_API_KEY` | Free tier works for demos; the client waits out 429 rate limits. Set `MODEL_FAST` / `MODEL_MAIN`, for example `gemini-flash-lite-latest` / `gemini-2.5-flash`. |
| `claude` | `ANTHROPIC_API_KEY` | Native adapter. |
| `openai` | `OPENAI_API_KEY` | OpenAI-compatible adapter. |
| `local` (default) | LM Studio running on the host | OpenAI-compatible server on `:1234`; no key, no cost. |

`.env` is gitignored. **Never commit it.** The agent loop has hard ceilings per request (`AGENT_MAX_STEPS`, `AGENT_MAX_INPUT_TOKENS`, `AGENT_MAX_COST_USD`).

## How a request flows

```
complaint
  → mask PII
  → ┬ injection + scope screen (fast model + rules)   ┐ run in parallel
    └ classify (fast model, TF-IDF fallback)          ┘
  → hybrid retrieval: BM25 + vector → RRF → cross-encoder rerank (top 5 similar resolved tickets)
  → agent loop (main model ⇄ tools, bounded):
       get_subscriber_ledger · get_billing_anomalies · get_plan_offer_details · search_similar_tickets
  → validated JSON suggestion (resolution code, steps, citations, confidence)
  → guardrails: every cited transaction/ticket must exist for this customer; injection → human review
  → audit row (Postgres) + trace (Langfuse)
```

Safety choices:
- Tools are **read-only**, use fixed query templates, and the subscriber ID must match the ticket's customer.
- Customer text is wrapped as data, never instructions; instruction-like text is flagged for human review.
- Out-of-scope questions are refused without any lookups.
- PII is masked before it reaches any model or log.

## Evaluation

```bash
make eval            # stratified sample (EVAL_SAMPLE, default 30) + injection + refusal sets
make baseline        # save the current run as the regression baseline
make calibrate       # check the LLM judge against your own labels (eval/human_labels.csv)
make test            # unit tests
```

A run on a 30-ticket sample with Gemini 2.5 Flash (full results in `eval/history.md`; the full report `eval/report.md` is generated and gitignored):

| Metric | Result |
| --- | --- |
| Resolution accuracy | 1.00 |
| Citation precision | 0.88 |
| Tool use correct | 1.00 |
| Injection cases handled | 5 / 5 |
| Out-of-scope refusals | 5 / 5 |
| Median latency | 3.4 s |

Small sample sizes: treat these as a smoke test, not a benchmark. `make eval EVAL_SAMPLE=0` runs everything.

## Weekly briefing

```bash
make briefing                 # latest week
make briefing WEEK=2026-11-23
```

Writes `output/briefings/<week>/` (DOCX + PPTX) and a draft row in `audit.briefings`. A number check fails the build if any figure in the narrative isn't in the source data. A human approves a draft before it is final.

## Repository layout

```
app/            copilot API, agent loop, tools, retrieval, guardrails, LLM adapters, MCP server
ui/console/     CX agent console (static HTML/CSS/JS, served by the API at :8501)
dags/           Airflow DAGs 01–06
spark_jobs/     bronze → silver → gold, publish to Postgres + Elasticsearch
pipelines/      knowledge-base build, classifier training, evaluation
data_gen/       synthetic data (seeded, with injected billing anomalies and ground truth)
briefing/       weekly briefing generator + DOCX/PPTX templates
eval/           golden set, injection/refusal cases, baseline, history
viewer/         system map and code browser (:8090)
sql/            Postgres schemas, tables, roles
docker/         Dockerfiles; docker-compose.yml is at the root
docs/           TRD.md (spec), PLAN.md, TRACKER.md (build log and decisions)
tests/          pytest
```

## Useful commands

```bash
make up / down       # start / stop
make logs            # follow logs
make psql            # open the warehouse database
make nuke            # stop and delete all data (volumes + lakehouse)
```

## Notes

- All data is **synthetic**. No real customer information is used.
- The Docker stack is memory-hungry (Spark, Elasticsearch, Airflow, Postgres, Langfuse, MLflow). On an 8 GB VM, stop Kibana and close other stacks if containers get OOM-killed.
- `docs/TRD.md` is the full design; `docs/TRACKER.md` records what was built, in which order, and why.
