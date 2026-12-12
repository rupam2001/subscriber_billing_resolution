# Build Plan: Billing Resolution Copilot (local), TRD v2

Source of truth: `docs/TRD.md` (v2: Claude + PySpark/Delta + MCP + briefing + governance).
Progress: `docs/TRACKER.md`. System map: http://localhost:8090 (`viewer/`).

## 0. One-command requirement

```bash
cp .env.example .env      # add ANTHROPIC_API_KEY (or keep LLM_PROVIDER=local for LM Studio)
docker compose up -d
```

The TRD assumes `docker compose up` plus `make` commands. To get to one command:

| Need | How |
| --- | --- |
| Pipelines run without clicks | A one-shot `bootstrap` service waits for Airflow, unpauses the DAGs, triggers `dag_01_ingest` if the lakehouse is empty, and imports the Kibana data views. Airflow Datasets chain the rest: 01 → 02 + 03 → 04. |
| No surprise API spend | `dag_05_evaluate` (200 × agent runs + judge) and `dag_06_weekly_briefing` don't run on boot; trigger them from the viewer or Airflow. `EVAL_ON_BOOT=true` changes that. |
| API comes up before training ends | The classifier is Haiku-first. The TF-IDF fallback is picked up from MLflow once `champion` exists (checked every 60 s). |
| LLM works without a key | `LLM_PROVIDER=local` (LM Studio on the host) is the dev default. Set `LLM_PROVIDER=claude` + `ANTHROPIC_API_KEY` for the final eval and demo (TRD's swap rule: rerun the full eval after the switch). |

The `Makefile` stays for convenience (`make psql`, `make eval`, `make briefing`, `make demo`, `make mcp`), but nothing requires it.

### Startup order

```
postgres ─┬─> airflow (Java 17 + PySpark + delta-spark) ─┐
          ├─> mlflow                                      │
          └─> langfuse                                    ├─> bootstrap (one-shot)
elasticsearch ─> kibana ──────────────────────────────────┘
postgres + elasticsearch + mlflow + langfuse ─> api ─> ui
viewer (independent; reads everything, read-only + DAG trigger)
LLM: Claude API (internet) or LM Studio on host.docker.internal:1234
```

## 1. TRD v2 inconsistencies, and how this plan resolves them

| # | TRD says | Resolution |
| --- | --- | --- |
| 1 | §5 DAG table: `train_baseline_tfidf` + `train_distilbert` → `compare_and_register` | §2 and §5 task details say **TF-IDF only**; the Haiku comparison is in eval. `dag_04` = `build_train_test_split → train_baseline_tfidf → register_champion`. |
| 2 | §5 DAG table: `dag_02` ends with `index_ledger_to_es` | Task details define **`publish_serving`** (mirror gold → Postgres + ledger → ES). `dag_02` ends with `publish_serving`. |
| 3 | §6 `/health` checks "Ollama" | Checks the **configured LLM provider** (free model-list call, no tokens). |
| 4 | §3 Compose table lists Ollama and omits Langfuse | Langfuse is in Compose; there's no Ollama (LM Studio on the host is the `local` adapter). |
| 5 | §3 ports 8080 / 5000 | On this machine 8080 (another Airflow), 5000 (AirPlay) and 3000/3001 are taken: Airflow **8081**, MLflow **5001**, Langfuse **3030**. |
| 6 | §4 "Tables (Postgres warehouse DB)" includes bronze/silver | Bronze/silver/gold are **Delta** in `./lakehouse`. Postgres holds the gold **mirror**, `ref`, feedback, `audit`, `meta` (ground truth, DQ, lineage). |
| 7 | §3 "API loads the champion classifier at startup" | Only as the **fallback**; Haiku is the primary classifier (§6 step 3). |
| 8 | §4 `--paraphrase` uses Ollama | Uses the LLM adapter (`MODEL_FAST`). |
| 9 | §7 has safety + judge layers, but §5 `dag_05` has no tasks for them | `dag_05` adds `eval_safety` and `eval_judge` before `log_report`. |
| 10 | §6b "Airflow task `generate_weekly_briefing`", no DAG | New **`dag_06_weekly_briefing`** (`@weekly` + manual): `build_inputs → generate_weekly_briefing → number_check → save_draft`. |
| 11 | §7 regression rule says "evidence precision" | Same thing as **citation accuracy** in the metrics table. |

## 2. Architecture decisions

1. **Spark runs inside the Airflow image** (Java 17 + `pyspark` + `delta-spark`, `local[*]`, driver 2 GB). Tasks are `BashOperator`s running `python -m spark_jobs.<job>`, which is also the TRD's plain-script fallback. Delta jars are downloaded once at image build (a warm-up step), so first runs need no network.
2. **Lakehouse** = `./lakehouse/{bronze,silver,gold}/<table>`, bind-mounted into Airflow (read/write) and the viewer (read-only, delta-rs). Lineage = `meta.lineage` rows + Delta `DESCRIBE HISTORY` (shown in the viewer).
3. **Postgres `warehouse`** schemas: `gold` (mirror + `copilot_feedback`), `ref` (plans, offers), `audit` (`requests`, `tool_calls`, `briefings`), `meta` (`ground_truth`, `dq_results`, `lineage`). Roles: `copilot_ro` (SELECT on `gold` + `ref` only), `viewer_ro` (SELECT on everything), plus documented catalog-style grants per table in `docs/decisions.md`.
4. **LLM layer** (`app/llm.py`): `chat(messages, tools, schema) -> {text, tool_calls, usage}`, with `ClaudeAdapter`, `OpenAIAdapter`, `GeminiAdapter` and `LocalAdapter` (OpenAI-compatible → LM Studio). Internal message/tool types only. Backoff with jitter on 429/529/503/timeouts (max 3), then fallback. A cost meter uses a per-provider price table in config. `cache_control` on the system prompt + tools for Claude.
5. **Models:** `MODEL_FAST` (Haiku) handles classification, the injection screen and briefing subagents; `MODEL_MAIN` (Sonnet) handles the tool loop answer and the briefing orchestrator. Defaults are `claude-haiku-5-5` and `claude-sonnet-5-5`, checked against the Claude API docs in Phase 4.
6. **Agent loop** (`app/agent.py`, hand-written): mask → injection screen → classify → retrieve + rerank → tool loop (parallel calls via a thread pool, `is_error` results, max 4 steps, input-token and cost ceilings) → Pydantic JSON with `citations[]` → guardrails → audit + Langfuse trace. Any ceiling hit gives a safe "needs human review" answer.
7. **MCP server** (`app/mcp_server.py`, FastMCP) wraps the same `tools.py` functions; `make mcp` prints the Claude Code connect command.
8. **Retrieval:** BM25 + kNN (k=20) → RRF (k=60) → category filter at confidence ≥ 0.6 → `cross-encoder/ms-marco-MiniLM-L-6-v2` rerank → top 5. Models are cached in a shared `hf-cache` volume.
9. **Langfuse v2** (single container, uses our Postgres with its own `langfuse` DB, headless init of project keys via env) instead of v3 (which adds ClickHouse + Redis + MinIO, about 3 GB more RAM). *To confirm.*
10. **Eval:** DeepEval (pytest-native, judge model configurable to Claude) for faithfulness and relevancy, plus exact-match metrics. Every metric is logged as metric, value and n to MLflow `copilot-eval`; reports go to `eval/report.md` and `eval/history.md`; `tests/test_eval_gate.py` is the CI gate.
11. **Briefing:** numbers are computed in code from gold; the Sonnet orchestrator + one Haiku subagent per category write the narrative; `python-docx` / `python-pptx` fill templates; a number check compares every number in the text to the source; the briefing is recorded in `audit.briefings` as a draft.
12. **Streamlit roles:** two hard-coded logins (`cx_agent`, `supervisor`); only the supervisor sees the audit view.
13. **Typed code:** `mypy` on `app/`, `pipelines/`, `spark_jobs/`; `pytest` for unit tests.

## 3. Compose services

| Service | Image | Host port | Notes |
| --- | --- | --- | --- |
| `postgres` | postgres:16 | 5432 | init creates DBs `warehouse`, `airflow`, `langfuse`; schemas; roles |
| `elasticsearch` | elasticsearch:8.15 | 9200 | single node, security off, 1 GB heap |
| `kibana` | kibana:8.15 | 5601 | data views + feedback panel imported by bootstrap |
| `mlflow` | build `docker/mlflow.Dockerfile` | 5001 | SQLite + `--serve-artifacts` |
| `langfuse` | langfuse/langfuse:2 | 3030 | Postgres DB `langfuse`; init keys from env |
| `airflow` | build `docker/airflow.Dockerfile` | 8081 | standalone, LocalExecutor, Java 17, PySpark, delta-spark; mounts `dags/ spark_jobs/ pipelines/ data/ lakehouse/ briefing/ eval/` |
| `bootstrap` | airflow image, one-shot | – | unpause, trigger dag_01 if empty, Kibana objects |
| `api` | build `app/` | 8000 | FastAPI + agent + MCP (stdio entrypoint too) |
| `ui` | build `ui/` | 8501 | Streamlit, two roles |
| `viewer` | build `viewer/` | 8090 | ✅ built: architecture, DAG trigger, data + Delta history |

The `lite` profile drops Kibana and Langfuse (the TRD's under-16 GB option). The LLM is external: the Claude API, or LM Studio on the host.

**RAM:** Docker Desktop currently has **8 GB**. The estimate is ES 1.3 + Kibana 0.8 + Airflow/Spark 3.5 + API (torch, MiniLM, cross-encoder) 1.2 + Postgres/MLflow/Langfuse/UI/viewer 1.2, about **8 GB**. Raise Docker to **10–12 GB**, or use `lite`.

## 4. Repo layout (TRD §3, plus additions)

```
docker-compose.yml  .env.example  Makefile  config.py  pyproject.toml (mypy, pytest)
docker/            airflow.Dockerfile, mlflow.Dockerfile
sql/init/          00_dbs.sql, 10_schemas.sql, 20_roles.sql
scripts/bootstrap.py
lakehouse/         Delta tables (gitignored)
data_gen/          generate.py, templates.py
spark_jobs/        common.py (SparkSession + Delta), bronze.py, silver.py, gold.py, publish_serving.py
pipelines/         build_kb.py, train_classifier.py, evaluate.py
dags/              dag_01 … dag_06
app/               main.py, agent.py, tools.py, tool_schemas.py, retrieval.py, llm.py, guardrails.py, audit.py, pii.py, mcp_server.py, classifier.py, schemas.py
briefing/          generate_briefing.py, templates/
prompts/           system_v1.md, classify_v1.md, injection_v1.md, briefing_v1.md, judge_v1.md
ui/app.py
viewer/            ✅ system map
eval/              golden_set.jsonl, injection_cases.jsonl, human_labels.csv, report.md, history.md, baseline.json
tests/
docs/              TRD.md, PLAN.md, TRACKER.md, runbook.md, decisions.md
```

## 5. Phases

TRD §8 phases 1–7, plus Phase V (already done), Phase 0 and a final one-command hardening phase. Commit after each phase.

| Phase | Build | Done when | Est. |
| --- | --- | --- | --- |
| **V. System map** ✅ | `viewer/` | Map, DAGs and data visible at :8090 | done |
| **0. Repo hygiene** | `git init`, `pyproject.toml` (mypy, pytest), README stub | first commit | 15 min |
| **1. Skeleton** | Compose (Postgres, Airflow+Spark, ES, Kibana, MLflow, Langfuse, API/UI stubs), SQL init + roles, typed `config.py`, `bootstrap`, Makefile | `docker compose up -d` → all healthy; Airflow, Kibana, MLflow, Langfuse, Swagger, Streamlit load; viewer is all green except the LLM if no key; `spark-submit` smoke test writes a Delta table | 1–1.5 h |
| **2. Lakehouse** | `data_gen/`, `spark_jobs/` bronze → silver (MERGE, masking, DQ → `meta.dq_results`) → gold (features, rules, IForest, `meta.lineage`), `publish_serving`, `dag_01`, `dag_02` | DAGs green with no clicks; Delta history shows versions in the viewer; re-run adds no duplicates; rule recall vs ground truth logged | 2 h |
| **3. Retrieval** | `curate_tickets`, embed + index (`dag_03`), `retrieval.py` (BM25 + kNN + RRF + rerank, ticket_id citations), TF-IDF fallback (`dag_04`) | A sample query returns sensible tickets with IDs and ranks; `ticket-classifier@champion` in MLflow | 1.5 h |
| **4. Claude agent + MCP** | `tool_schemas.py`, `tools.py`, `llm.py` adapters, `agent.py` loop (ceilings, retries, parallel tools, caching, structured output), `guardrails.py` (injection, citations, refusal), `audit.py`, Langfuse tracing, `mcp_server.py`, Streamlit with roles | A duplicate-charge complaint → `REFUND_DUPLICATE` citing the right txn IDs; the same tools work from Claude Code over MCP; the request shows in `audit.requests` and Langfuse | 2.5–3 h |
| **5. Evaluation** | Golden set, 20 injection cases, 30 human labels, `evaluate.py`, DeepEval, judge calibration, `dag_05`, MLflow logging, Haiku vs Sonnet rerun, gate test | `eval/report.md` has metric, value and n for every row; `eval/history.md` has the first rows | 1.5 h |
| **6. Briefing** | `dag_06`, orchestrator + subagents, DOCX + PPTX templates, number check, `audit.briefings` | `make briefing` (or the DAG) writes both files with citations; the number check passes | 1.5 h |
| **7. Polish** | TF-IDF vs Haiku write-up, Langfuse dashboard, Kibana feedback panel, `runbook.md` (3 real failures), `decisions.md` | Another engineer can run it from the docs | 1 h |
| **8. One-command hardening** | Clean slate `docker compose down -v && up -d`, README, `lite` profile test | Green pipeline from nothing, no manual steps | 30 min |

If time runs short: skip 7 first, then cut 6 to DOCX only (as the TRD says).

## 6. Testing

- **Unit:** PII masking (planted PII), RRF merge, rerank ordering, guardrails (citations, refusal, injection flag), Pydantic schemas, adapter conversions (Claude ↔ internal ↔ OpenAI), loop termination (steps, token ceiling, cost ceiling, `is_error` path) with a fake adapter, generator determinism, briefing number check.
- **Pipeline:** DQ checks in the DAG; idempotency test (run twice, counts unchanged); rule recall vs ground truth.
- **Integration:** `make smoke` runs 3 canned `/suggest` calls (duplicate charge, injection, general query).
- **Gate:** `tests/test_eval_gate.py` against `eval/baseline.json`.
- **Types:** `mypy --strict` on `app/`.

## 7. Risks

| Risk | Mitigation |
| --- | --- |
| RAM (Spark + ES + torch) on 8 GB Docker | Raise to 10–12 GB; `lite` profile; Spark driver 2 GB; dag_02 and dag_03 run one at a time (pool size 1 for Spark tasks) |
| delta-spark jar download / version mismatch | Pin pyspark 3.5.x + delta-spark 3.2.x; warm the Ivy cache at image build |
| Claude API spend | Haiku for most calls; ceilings per request; eval not on boot; `EVAL_SAMPLE` for dry runs on `local` |
| LM Studio model with weak tool calling (dev) | Fine for wiring; final numbers on Claude per the TRD swap rule |
| Langfuse v3 complexity | Use v2 (one container) |
| Airflow standalone flakiness | Every task runs as `python -m …`; `make pipeline` runs them all without Airflow |

## 8. Decisions to confirm

1. **Dev LLM provider:** `local` (LM Studio, free) during the build, `claude` for the final eval and demo? Do you have an `ANTHROPIC_API_KEY`, or Bedrock (TRD open question)?
2. **Langfuse v2** (one container) instead of v3?
3. **DeepEval** (recommended) or RAGAS?
4. **Docker memory:** can you raise Docker Desktop to 10–12 GB, or should we default to `lite`?
