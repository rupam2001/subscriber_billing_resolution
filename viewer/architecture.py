"""The system map: every component, its production replacement, the DAGs and the data sources.

Single source of truth for the viewer (aligned with docs/TRD.md v2). When a DAG, table or
component changes, update it here.

Layout: a grid of `col` (0-7) x `row`; `span` widens a node across columns.
  row 0  offline data pipelines (Airflow → PySpark / Python tasks)
  row 1  shared stores
  row 2  online request path
  row 3  models, guardrails and batch AI workflows
"""

# kind: source | compute | store | serving | model | ui | external
NODES = [
    # ── Banner: orchestration ─────────────────────────────────────────────────
    {
        "id": "orchestrator", "banner": True, "kind": "compute",
        "name": "Orchestration",
        "what": "Six DAGs stand in for Databricks Jobs. Data tasks submit PySpark jobs (spark_jobs/) that read and write Delta tables; Airflow Datasets chain ingest → anomalies + KB → train. Every task is also runnable as python -m <module>.",
        "local": {"tech": "Apache Airflow 2 (LocalExecutor)", "detail": "One container runs scheduler + webserver, with Java 17 + PySpark in local mode for the Spark tasks."},
        "prod": {"tech": "Databricks Jobs", "alts": ["Databricks Workflows / Jobs", "Amazon MWAA", "Astronomer"],
                 "why": "Same job code; Jobs adds clusters, retries and lineage in Unity Catalog."},
        "probe": "airflow", "link": "airflow",
    },

    # ── Row 0: offline data pipelines ─────────────────────────────────────────
    {
        "id": "sources", "col": 0, "row": 0, "kind": "source",
        "name": "Source systems",
        "what": "Billing ledger (charges, credits, refunds, offer benefits) and CRM complaint tickets.",
        "local": {"tech": "Synthetic generator", "detail": "data_gen/generate.py, fixed seed, injects 5 known anomaly types and links tickets to them (ground truth). Optional --paraphrase via the LLM adapter."},
        "prod": {"tech": "BSS / billing + CRM", "alts": ["Charging system ledger exports", "Salesforce Service Cloud / Zendesk"],
                 "why": "Real systems of record; the generator mimics their export shape."},
        "tasks": ["dag_01_ingest.generate_batch"], "probe": "airflow",
    },
    {
        "id": "landing", "col": 1, "row": 0, "kind": "store",
        "name": "Raw file drops",
        "what": "Immutable CSV/JSON drops per batch; bronze records source_file for lineage.",
        "local": {"tech": "./data volume (CSV/JSON)", "detail": "Generator writes ledger_*.csv and tickets_*.json per batch."},
        "prod": {"tech": "Unity Catalog Volume on S3/ADLS", "alts": ["UC Volumes", "S3 / ADLS landing zone", "Auto Loader source"],
                 "why": "Governed raw files, replayable."},
        "tasks": ["dag_01_ingest.generate_batch"], "probe": None,
    },
    {
        "id": "spark_bronze", "col": 2, "row": 0, "kind": "compute",
        "name": "Bronze job",
        "what": "Reads the raw drops and appends to bronze Delta tables with ingested_at and source_file.",
        "local": {"tech": "PySpark + delta-spark", "detail": "spark_jobs/bronze.py, local[*], driver 2 GB."},
        "prod": {"tech": "Databricks job (Auto Loader)", "alts": ["Auto Loader / COPY INTO", "Delta Live Tables"],
                 "why": "Incremental file ingestion with schema evolution."},
        "tasks": ["dag_01_ingest.load_bronze_ledger", "dag_01_ingest.load_bronze_tickets"], "probe": "airflow",
    },
    {
        "id": "spark_silver", "col": 3, "row": 0, "kind": "compute",
        "name": "Silver job + DQ",
        "what": "Casts, dedups, masks PII, computes row_hash, Delta MERGE (update only when row_hash differs). DQ checks write meta.dq_results; any failure turns the task red.",
        "local": {"tech": "PySpark MERGE INTO", "detail": "spark_jobs/silver.py — MERGE … WHEN MATCHED AND row_hash differs THEN UPDATE WHEN NOT MATCHED THEN INSERT."},
        "prod": {"tech": "Databricks job + DLT expectations", "alts": ["Delta MERGE on Databricks", "DLT expectations / Lakehouse Monitoring", "UC column masks"],
                 "why": "Same MERGE; masking becomes a UC column mask."},
        "tasks": ["dag_01_ingest.transform_silver", "dag_01_ingest.dq_checks"], "probe": "airflow",
    },
    {
        "id": "spark_gold", "col": 4, "row": 0, "kind": "model",
        "name": "Gold job: anomalies",
        "what": "Monthly features, one Spark SQL rule per anomaly type, Isolation Forest (method = iforest, kept separate). Records lineage (source tables + run id) in meta.lineage.",
        "local": {"tech": "Spark SQL rules + sklearn IForest", "detail": "spark_jobs/gold.py, contamination 0.03."},
        "prod": {"tech": "Databricks job (Spark + sklearn)", "alts": ["Databricks job", "Pandas UDF for IForest scoring"],
                 "why": "Runs next to the data; lineage captured by Unity Catalog."},
        "tasks": ["dag_02_anomalies.build_features", "dag_02_anomalies.rule_detection",
                  "dag_02_anomalies.iforest_detection", "dag_02_anomalies.write_gold_anomalies"], "probe": "airflow",
    },
    {
        "id": "publish", "col": 5, "row": 0, "kind": "compute",
        "name": "Publish serving",
        "what": "Mirrors gold tables to Postgres for fast parameterized tool reads and indexes the last 90 days of ledger into ES.",
        "local": {"tech": "PySpark → JDBC + ES bulk", "detail": "spark_jobs/publish_serving.py — overwrite gold.* mirror in Postgres, bulk-index ledger to ES."},
        "prod": {"tech": "Databricks SQL warehouse / Lakebase", "alts": ["Query gold via SQL warehouse", "Lakebase (Postgres) synced tables", "Online tables"],
                 "why": "Low-latency reads for tools without a copy job."},
        "tasks": ["dag_02_anomalies.publish_serving"], "probe": "airflow",
    },
    {
        "id": "kb_build", "col": 6, "row": 0, "kind": "model",
        "name": "KB build + embed",
        "what": "Curates resolved, high-CSAT tickets (minus golden set), embeds only new/changed rows (row_hash), upserts to kb_tickets (doc id = ticket_id).",
        "local": {"tech": "MiniLM-L6-v2 (384d, CPU)", "detail": "pipelines/build_kb.py, batch 64."},
        "prod": {"tech": "Databricks Vector Search", "alts": ["Vector Search delta-sync index", "Managed embedding endpoint"],
                 "why": "Index stays in sync with the Delta table."},
        "tasks": ["dag_03_build_kb.curate_tickets", "dag_03_build_kb.select_new_or_changed", "dag_03_build_kb.embed_batch",
                  "dag_03_build_kb.upsert_es_kb", "dag_03_build_kb.kb_stats"], "probe": "airflow",
    },
    {
        "id": "training", "col": 7, "row": 0, "kind": "model",
        "name": "Classifier training",
        "what": "TF-IDF + logistic regression baseline, logged to MLflow and registered as champion. It is the fallback when the Haiku classifier call fails; the Haiku comparison happens in evaluation.",
        "local": {"tech": "scikit-learn TF-IDF + LR", "detail": "pipelines/train_classifier.py."},
        "prod": {"tech": "Databricks ML + MLflow", "alts": ["Databricks ML runtime", "SageMaker Training"],
                 "why": "Same code; registry in Unity Catalog."},
        "tasks": ["dag_04_train_classifier.build_train_test_split", "dag_04_train_classifier.train_baseline_tfidf",
                  "dag_04_train_classifier.register_champion"], "probe": "airflow",
    },

    # ── Row 1: shared stores ──────────────────────────────────────────────────
    {
        "id": "audit", "col": 0, "row": 1, "kind": "store",
        "name": "Audit trail",
        "what": "audit.requests, audit.tool_calls (inputs, outputs, tool args, model, prompt version, tokens, cost) and audit.briefings (draft → approved).",
        "local": {"tech": "Postgres 16 · audit schema", "detail": "Supervisors see model, tokens, cost and the trace link in the console."},
        "prod": {"tech": "Delta audit tables + UC audit logs", "alts": ["Delta tables in a governed schema", "Unity Catalog system tables"],
                 "why": "Queryable, access-controlled audit."},
        "data": ["pg.audit.requests", "pg.audit.tool_calls", "pg.audit.briefings"], "probe": "postgres",
    },
    {
        "id": "observability", "col": 1, "row": 1, "kind": "store",
        "name": "Traces + dashboards",
        "what": "Langfuse: per-request trace, tokens, cost, latency, cache hits. Kibana: ledger / KB discovery and the feedback acceptance-rate panel.",
        "local": {"tech": "Langfuse (self-hosted) + Kibana", "detail": "Langfuse on :3030; Kibana on :5601."},
        "prod": {"tech": "Langfuse / MLflow Tracing", "alts": ["Langfuse Cloud", "MLflow Tracing on Databricks", "Grafana"],
                 "why": "LLM-aware tracing with cost."},
        "probe": "langfuse", "link": "langfuse",
    },
    {
        "id": "lakehouse", "col": 2, "row": 1, "span": 3, "kind": "store",
        "name": "Lakehouse (Delta)",
        "what": "bronze → silver → gold Delta tables under ./lakehouse. DESCRIBE HISTORY shows every version; meta.lineage records source tables + run id per gold table.",
        "local": {"tech": "Delta Lake on local disk", "detail": "lakehouse/bronze, silver, gold — written by PySpark, read by the viewer with delta-rs."},
        "prod": {"tech": "Delta + Unity Catalog", "alts": ["Unity Catalog managed tables", "Catalog-style grants per table"],
                 "why": "Same format; UC adds grants and lineage."},
        "data": ["delta.bronze.ledger_raw", "delta.bronze.tickets_raw", "delta.silver.ledger", "delta.silver.tickets",
                 "delta.gold.subscriber_anomalies", "delta.gold.kb_tickets", "pg.meta.dq_results", "pg.meta.lineage"],
        "probe": None,
    },
    {
        "id": "serving", "col": 5, "row": 1, "kind": "store",
        "name": "Serving store",
        "what": "Gold mirror for fast parameterized reads, plans/offers, feedback. Agent tools connect as copilot_ro (SELECT on gold + ref only). Ground truth in meta is eval-only.",
        "local": {"tech": "Postgres 16", "detail": "gold.*, ref.*, meta.ground_truth; role copilot_ro."},
        "prod": {"tech": "Databricks SQL warehouse", "alts": ["SQL warehouse", "Lakebase (Postgres)"],
                 "why": "UC grants replace the Postgres role."},
        "data": ["pg.gold.subscriber_anomalies", "pg.gold.kb_tickets", "pg.ref.plans", "pg.ref.offers",
                 "pg.gold.copilot_feedback", "pg.meta.ground_truth"], "probe": "postgres",
    },
    {
        "id": "search", "col": 6, "row": 1, "kind": "store",
        "name": "Search + vectors",
        "what": "kb_tickets: BM25 text + 384-d dense_vector. ledger: last 90 days for fast tool lookups.",
        "local": {"tech": "Elasticsearch 8 (single node)", "detail": "Indices kb_tickets, ledger. Security off locally."},
        "prod": {"tech": "Databricks Vector Search", "alts": ["Vector Search (hybrid)", "Elastic Cloud"],
                 "why": "Hybrid keyword + vector in one managed index."},
        "data": ["es.kb_tickets", "es.ledger"], "probe": "elasticsearch", "link": "kibana",
    },
    {
        "id": "registry", "col": 7, "row": 1, "kind": "store",
        "name": "MLflow",
        "what": "Classifier runs + ticket-classifier@champion; copilot-eval runs with metric, value and n; prompt versions.",
        "local": {"tech": "MLflow (SQLite + served artifacts)", "detail": "Experiments: ticket-classifier, copilot-eval."},
        "prod": {"tech": "Managed MLflow (UC models)", "alts": ["MLflow on Databricks", "UC model registry"],
                 "why": "Same API; alias-based promotion."},
        "data": ["mlflow.models", "mlflow.runs"], "probe": "mlflow", "link": "mlflow",
    },

    # ── Row 2: online request path ────────────────────────────────────────────
    {
        "id": "cx_ui", "col": 0, "row": 2, "kind": "ui",
        "name": "CX agent console",
        "what": "Ticket queue → customer, plan, anomaly flags and ledger → copilot suggestion with clickable sources → Accept / Edit / Reject. Agent vs supervisor view (tokens, cost, trace, code links).",
        "local": {"tech": "Static web app served by the API", "detail": "ui/console/ (HTML + JS, no build step) at :8501 → api /console."},
        "prod": {"tech": "Client-facing app", "alts": ["Databricks App", "CX desktop widget"],
                 "why": "Lives where agents work."},
        "probe": "ui", "link": "ui",
    },
    {
        "id": "api", "col": 1, "row": 2, "kind": "serving",
        "name": "Copilot API",
        "what": "POST /suggest, POST /feedback, GET /health.",
        "local": {"tech": "FastAPI in Docker", "detail": "app/main.py"},
        "prod": {"tech": "Databricks model serving / EKS", "alts": ["Databricks Apps / model serving", "FastAPI on EKS"],
                 "why": "Same container shape."},
        "data": ["pg.gold.copilot_feedback"], "probe": "api", "link": "api",
    },
    {
        "id": "agent", "col": 2, "row": 2, "kind": "serving",
        "name": "Agent loop",
        "what": "Mask → injection screen → classify → retrieve → tool loop (parallel calls, is_error results, max 4 steps, token + cost ceiling) → cited JSON → guardrails → audit + trace.",
        "local": {"tech": "Hand-written loop (agent.py)", "detail": "No framework. Internal message/tool types; Pydantic output; ceiling hit → safe 'needs human review'."},
        "prod": {"tech": "Same loop on Claude", "alts": ["Claude Messages API tool use", "Claude on Bedrock"],
                 "why": "Every line explainable: termination, retries, ceilings."},
        "probe": "api",
    },
    {
        "id": "classifier", "col": 3, "row": 2, "kind": "model",
        "name": "Classifier",
        "what": "Haiku zero-shot with structured output (category + confidence). TF-IDF champion from MLflow is the fallback if the API fails.",
        "local": {"tech": "Haiku + TF-IDF fallback", "detail": "MODEL_FAST; champion loaded from MLflow at startup."},
        "prod": {"tech": "Claude Haiku on Bedrock", "alts": ["Haiku on Bedrock / Databricks serving", "TF-IDF fallback in-pod"],
                 "why": "Cheap, fast, no training loop; baseline kept for resilience."},
        "probe": "api",
    },
    {
        "id": "mcp_client", "col": 4, "row": 2, "kind": "external",
        "name": "MCP clients",
        "what": "Claude Code / Claude Desktop connect to the MCP server and use the same 4 tools outside the app.",
        "local": {"tech": "Claude Code / Desktop", "detail": "Connect to app/mcp_server.py (FastMCP)."},
        "prod": {"tech": "Any MCP client", "alts": ["Claude Code", "Claude Desktop", "Other agents"],
                 "why": "One tool contract, model-independent."},
        "probe": None,
    },
    {
        "id": "tools", "col": 5, "row": 2, "kind": "serving",
        "name": "Tools + MCP server",
        "what": "search_similar_tickets, get_subscriber_ledger, get_billing_anomalies, get_plan_offer_details. Schemas written once (tool_schemas.py). No free-form SQL.",
        "local": {"tech": "tools.py + FastMCP", "detail": "API calls them in-process; mcp_server.py exposes the same functions."},
        "prod": {"tech": "MCP server", "alts": ["MCP server on Databricks Apps / EKS", "UC functions as tools"],
                 "why": "Core deliverable; same functions everywhere."},
        "probe": "api",
    },
    {
        "id": "retrieval", "col": 6, "row": 2, "kind": "serving",
        "name": "Hybrid retrieval + rerank",
        "what": "BM25 + kNN (k=20) → RRF (k=60) in Python → category filter if confidence ≥ 0.6 → cross-encoder rerank → top 5, each with ticket_id for citations.",
        "local": {"tech": "RRF + ms-marco MiniLM cross-encoder", "detail": "app/retrieval.py"},
        "prod": {"tech": "Vector Search hybrid + reranker", "alts": ["Databricks Vector Search hybrid", "Hosted reranker"],
                 "why": "Fusion and rerank pushed into the service."},
        "probe": "api",
    },

    # ── Row 3: models, guardrails, batch AI ───────────────────────────────────
    {
        "id": "llm", "col": 2, "row": 3, "kind": "model",
        "name": "LLM adapters",
        "what": "One interface chat(messages, tools, schema) → {text, tool_calls, usage}. ClaudeAdapter (Haiku fast / Sonnet main), OpenAI, Gemini, local (LM Studio). Retries with backoff on 429/529, cost meter, prompt caching.",
        "local": {"tech": "Claude API · LM Studio fallback", "detail": "LLM_PROVIDER = claude | openai | gemini | local; MODEL_FAST, MODEL_MAIN."},
        "prod": {"tech": "Claude on Bedrock / Databricks", "alts": ["Anthropic API", "Claude on Bedrock", "Databricks model serving"],
                 "why": "Swap by .env; rerun the eval suite on every swap."},
        "probe": "llm",
    },
    {
        "id": "guardrails", "col": 3, "row": 3, "kind": "serving",
        "name": "Guardrails",
        "what": "PII masking before every call; <customer_complaint> data tags + Haiku injection screen; cited txn_ids must belong to the subscriber, ticket_ids must be retrieved; out-of-scope → fixed refusal; no evidence → EXPLAIN_BILL.",
        "local": {"tech": "guardrails.py", "detail": "Any failure → needs_human_review = true."},
        "prod": {"tech": "Same checks + Bedrock Guardrails", "alts": ["Bedrock Guardrails", "AI Gateway guardrails (Databricks)"],
                 "why": "Groundedness is domain logic; keep in code."},
        "probe": "api",
    },
    {
        "id": "evaluation", "col": 5, "row": 3, "kind": "compute",
        "name": "Evaluation harness",
        "what": "Golden set n=200, injection n=20, refusal n=15, judge calibration n=30. Classifier and retrieval ablation on all 200; end-to-end on EVAL_SAMPLE (stratified) with an LLM judge. Every metric reported with n.",
        "local": {"tech": "evaluate.py + LLM judge + pytest gate", "detail": "MLflow copilot-eval; eval/report.md; eval/history.md; tests/test_eval_gate.py. Waits out 429s on rate-limited keys."},
        "prod": {"tech": "MLflow evaluate + CI gate", "alts": ["Mosaic AI Agent Evaluation", "Promptfoo / DeepEval in CI"],
                 "why": "Rerun on every prompt, schema or model change."},
        "tasks": ["dag_05_evaluate.load_golden_set", "dag_05_evaluate.eval_classifier", "dag_05_evaluate.eval_retrieval",
                  "dag_05_evaluate.eval_agent_end_to_end", "dag_05_evaluate.log_report"], "probe": "airflow",
    },
    {
        "id": "briefing", "col": 6, "row": 3, "kind": "model",
        "name": "Weekly briefing",
        "what": "Orchestrator (Sonnet) splits by anomaly category; one Haiku subagent per category with only its slice; merged outline → DOCX + PPTX. Numbers computed in code; a check verifies them. Saved as draft for approval.",
        "local": {"tech": "python-docx + python-pptx", "detail": "briefing/generate_briefing.py, templates in briefing/templates/."},
        "prod": {"tech": "Claude + document generation", "alts": ["Claude Skills / code execution", "Scheduled Databricks job"],
                 "why": "Mirrors the role's briefing + slides work."},
        "tasks": ["dag_06_weekly_briefing.build_inputs", "dag_06_weekly_briefing.generate_weekly_briefing",
                  "dag_06_weekly_briefing.number_check", "dag_06_weekly_briefing.render_documents",
                  "dag_06_weekly_briefing.save_draft"], "probe": "airflow",
    },
]

# Edges: (from, to, label, kind)  kind: data | read | call | model
EDGES = [
    ("sources", "landing", "batch drops", "data"),
    ("landing", "spark_bronze", "read raw", "data"),
    ("spark_bronze", "lakehouse", "append bronze", "data"),
    ("lakehouse", "spark_silver", "bronze", "read"),
    ("spark_silver", "lakehouse", "MERGE silver", "data"),
    ("lakehouse", "spark_gold", "silver", "read"),
    ("spark_gold", "lakehouse", "gold + lineage", "data"),
    ("lakehouse", "publish", "gold", "read"),
    ("publish", "serving", "mirror gold", "data"),
    ("publish", "search", "ledger 90d", "data"),
    ("lakehouse", "kb_build", "curated tickets", "read"),
    ("kb_build", "search", "text + vectors", "data"),
    ("lakehouse", "training", "train split", "read"),
    ("training", "registry", "TF-IDF champion", "model"),
    ("cx_ui", "api", "/suggest", "call"),
    ("api", "agent", "run", "call"),
    ("api", "serving", "feedback", "data"),
    ("agent", "classifier", "classify", "call"),
    ("registry", "classifier", "fallback model", "model"),
    ("agent", "tools", "tool calls", "call"),
    ("agent", "retrieval", "top 5", "call"),
    ("mcp_client", "tools", "MCP", "call"),
    ("tools", "serving", "anomalies, plans (ro)", "read"),
    ("tools", "search", "ledger", "read"),
    ("retrieval", "search", "BM25 + kNN", "read"),
    ("agent", "llm", "Sonnet tool loop", "call"),
    ("classifier", "llm", "Haiku", "call"),
    ("agent", "guardrails", "validate", "call"),
    ("agent", "audit", "audit rows", "data"),
    ("agent", "observability", "trace", "data"),
    ("evaluation", "agent", "golden set", "call"),
    ("evaluation", "registry", "eval runs", "model"),
    ("briefing", "serving", "gold KPIs", "read"),
    ("briefing", "llm", "orchestrator + subagents", "call"),
    ("briefing", "audit", "draft", "data"),
]

# ── DAGs ──────────────────────────────────────────────────────────────────────
DAGS = [
    {
        "id": "dag_01_ingest", "title": "Ingest (bronze → silver)", "tags": ["ingest"],
        "schedule": "Manual / @daily", "triggers_on": [], "emits": ["silver_ready"],
        "doc": "Generate a seeded batch, PySpark-append bronze in parallel, MERGE to silver with PII masking, write DQ results.",
        "tasks": [
            {"id": "generate_batch", "deps": [], "node": "sources", "what": "Write a seeded batch of ledger CSV + ticket JSON drops to ./data.", "outputs": []},
            {"id": "load_bronze_ledger", "deps": ["generate_batch"], "node": "spark_bronze", "what": "PySpark append to bronze.ledger_raw (Delta) with ingested_at, source_file.", "outputs": ["delta.bronze.ledger_raw"]},
            {"id": "load_bronze_tickets", "deps": ["generate_batch"], "node": "spark_bronze", "what": "PySpark append to bronze.tickets_raw (Delta).", "outputs": ["delta.bronze.tickets_raw"]},
            {"id": "transform_silver", "deps": ["load_bronze_ledger", "load_bronze_tickets"], "node": "spark_silver", "what": "Cast, dedup, mask PII, row_hash, Delta MERGE.", "outputs": ["delta.silver.ledger", "delta.silver.tickets"]},
            {"id": "dq_checks", "deps": ["transform_silver"], "node": "spark_silver", "what": "Counts > 0, no null keys, no negative debits, every ticket's subscriber exists → meta.dq_results.", "outputs": ["pg.meta.dq_results"]},
        ],
    },
    {
        "id": "dag_02_anomalies", "title": "Anomalies + publish serving", "tags": ["ml"],
        "schedule": "On dataset silver_ready", "triggers_on": ["silver_ready"], "emits": ["gold_published"],
        "doc": "Features, Spark SQL rules and Isolation Forest in parallel, gold anomalies with lineage, then mirror gold to Postgres and index the ledger to ES.",
        "tasks": [
            {"id": "build_features", "deps": [], "node": "spark_gold", "what": "Per-subscriber monthly features.", "outputs": []},
            {"id": "rule_detection", "deps": ["build_features"], "node": "spark_gold", "what": "One Spark SQL query per anomaly type.", "outputs": []},
            {"id": "iforest_detection", "deps": ["build_features"], "node": "spark_gold", "what": "Isolation Forest, contamination 0.03, method = iforest.", "outputs": []},
            {"id": "write_gold_anomalies", "deps": ["rule_detection", "iforest_detection"], "node": "spark_gold", "what": "Write gold.subscriber_anomalies (Delta) + meta.lineage row.", "outputs": ["delta.gold.subscriber_anomalies", "pg.meta.lineage"]},
            {"id": "publish_serving", "deps": ["write_gold_anomalies"], "node": "publish", "what": "Mirror gold to Postgres; bulk-index last 90 days of ledger to ES.", "outputs": ["pg.gold.subscriber_anomalies", "es.ledger"]},
        ],
    },
    {
        "id": "dag_03_build_kb", "title": "Build knowledge base", "tags": ["genai"],
        "schedule": "On dataset silver_ready", "triggers_on": ["silver_ready"], "emits": ["kb_ready"],
        "doc": "Curate resolved tickets into gold, embed only new/changed ones, upsert to the kb_tickets index.",
        "tasks": [
            {"id": "curate_tickets", "deps": [], "node": "kb_build", "what": "Resolved, not reopened, CSAT ≥ 4, not in golden set → gold.kb_tickets.", "outputs": ["delta.gold.kb_tickets", "pg.gold.kb_tickets"]},
            {"id": "select_new_or_changed", "deps": ["curate_tickets"], "node": "kb_build", "what": "Diff by row_hash against what is indexed.", "outputs": []},
            {"id": "embed_batch", "deps": ["select_new_or_changed"], "node": "kb_build", "what": "MiniLM embeddings of complaint + resolution, batch 64.", "outputs": []},
            {"id": "upsert_es_kb", "deps": ["embed_batch"], "node": "search", "what": "Upsert docs (id = ticket_id) with text + vector.", "outputs": ["es.kb_tickets"]},
            {"id": "kb_stats", "deps": ["upsert_es_kb"], "node": "kb_build", "what": "Log doc counts per category.", "outputs": []},
        ],
    },
    {
        "id": "dag_04_train_classifier", "title": "Train fallback classifier", "tags": ["ml"],
        "schedule": "On dataset kb_ready / manual", "triggers_on": ["kb_ready"], "emits": ["champion_registered"],
        "doc": "TF-IDF + logistic regression, logged to MLflow and registered as ticket-classifier@champion (the fallback for Haiku).",
        "tasks": [
            {"id": "build_train_test_split", "deps": [], "node": "training", "what": "Stratified split, golden set excluded.", "outputs": []},
            {"id": "train_baseline_tfidf", "deps": ["build_train_test_split"], "node": "training", "what": "TF-IDF + LR; per-class F1 + confusion matrix to MLflow.", "outputs": ["mlflow.runs"]},
            {"id": "register_champion", "deps": ["train_baseline_tfidf"], "node": "registry", "what": "Register model, set alias champion.", "outputs": ["mlflow.models"]},
        ],
    },
    {
        "id": "dag_05_evaluate", "title": "Evaluate", "tags": ["eval"],
        "schedule": "Manual (after any model / prompt / schema change)", "triggers_on": [], "emits": [],
        "doc": "Every layer on the golden set, each metric reported with n, logged to MLflow copilot-eval, with a failure report and a history row.",
        "tasks": [
            {"id": "load_golden_set", "deps": [], "node": "evaluation", "what": "200 held-out tickets + injection/refusal cases; EVAL_SAMPLE picks a stratified end-to-end sample.", "outputs": []},
            {"id": "eval_classifier", "deps": ["load_golden_set"], "node": "evaluation", "what": "TF-IDF macro F1 on all 200 (the LLM classifier is scored from the end-to-end answers).", "outputs": []},
            {"id": "eval_retrieval", "deps": ["eval_classifier"], "node": "evaluation", "what": "Recall@5, MRR@5, Precision@5: BM25 / vector / hybrid / hybrid + rerank (n = 200).", "outputs": []},
            {"id": "eval_agent_end_to_end", "deps": ["eval_retrieval"], "node": "evaluation", "what": "Through the API: tool use, resolution accuracy, citations, injection, refusal, general query, latency, cost; LLM judge per answer.", "outputs": []},
            {"id": "log_report", "deps": ["eval_agent_end_to_end"], "node": "evaluation", "what": "eval/report.md (metric, value, n + 10 worst failures), a row in eval/history.md, an MLflow copilot-eval run.", "outputs": ["mlflow.runs"]},
        ],
    },
    {
        "id": "dag_06_weekly_briefing", "title": "Weekly briefing (DOCX + PPTX)", "tags": ["genai"],
        "schedule": "Manual (BRIEFING_WEEKLY=true → Mondays 06:00)", "triggers_on": [], "emits": [],
        "doc": "Compute KPIs in code, orchestrator + per-category subagents write the narrative, render DOCX and PPTX, verify every number, save as draft for approval.",
        "tasks": [
            {"id": "build_inputs", "deps": [], "node": "briefing", "what": "Anomaly counts by type and plan, week-over-week change, top 20 tickets per category, acceptance rate.", "outputs": []},
            {"id": "generate_weekly_briefing", "deps": ["build_inputs"], "node": "briefing", "what": "One fast-model subagent per category (its slice only) + main-model orchestrator → narrative with citations.", "outputs": []},
            {"id": "number_check", "deps": ["generate_weekly_briefing"], "node": "briefing", "what": "Every number in the text must appear in the inputs computed from gold.", "outputs": []},
            {"id": "render_documents", "deps": ["number_check"], "node": "briefing", "what": "python-docx + python-pptx fill the templates → output/briefings/<week>/ (DOCX with citations appendix, PPTX with KPI chart).", "outputs": []},
            {"id": "save_draft", "deps": ["render_documents"], "node": "audit", "what": "Record draft in audit.briefings; a person approves it.", "outputs": ["pg.audit.briefings"]},
        ],
    },
]

# ── Data sources (whitelist: the viewer never runs any other query) ───────────
PG, ES, ML, DL = "postgres", "elasticsearch", "mlflow", "delta"

_LEDGER = ["txn_id", "subscriber_id", "txn_ts", "txn_type", "amount", "plan_id", "offer_id", "description"]
_TICKET = ["ticket_id", "subscriber_id", "created_ts", "channel", "complaint_text", "resolution_text", "resolution_code", "status", "reopened", "csat"]

DATA_SOURCES = {
    # Lakehouse (Delta, read with delta-rs)
    "delta.bronze.ledger_raw": {"engine": DL, "path": "bronze/ledger_raw", "group": "Lakehouse · bronze", "order_by": "txn_ts",
        "prod": "UC table main.bronze.ledger_raw", "columns": _LEDGER + ["source_system", "source_file", "ingested_at"]},
    "delta.bronze.tickets_raw": {"engine": DL, "path": "bronze/tickets_raw", "group": "Lakehouse · bronze", "order_by": "created_ts",
        "prod": "UC table main.bronze.tickets_raw", "columns": _TICKET + ["agent_notes", "source_file", "ingested_at"]},
    "delta.silver.ledger": {"engine": DL, "path": "silver/ledger", "group": "Lakehouse · silver", "order_by": "txn_ts",
        "prod": "UC table main.silver.ledger", "columns": _LEDGER + ["row_hash"]},
    "delta.silver.tickets": {"engine": DL, "path": "silver/tickets", "group": "Lakehouse · silver", "order_by": "created_ts",
        "prod": "UC table main.silver.tickets (column masks)", "columns": _TICKET + ["row_hash"]},
    "delta.gold.subscriber_anomalies": {"engine": DL, "path": "gold/subscriber_anomalies", "group": "Lakehouse · gold", "order_by": "detected_ts",
        "prod": "UC table main.gold.subscriber_anomalies", "columns": ["subscriber_id", "anomaly_type", "txn_ids", "detected_ts", "method", "score"]},
    "delta.gold.kb_tickets": {"engine": DL, "path": "gold/kb_tickets", "group": "Lakehouse · gold", "order_by": None,
        "prod": "UC table main.gold.kb_tickets", "columns": ["ticket_id", "subscriber_id", "category", "plan_type", "complaint_text", "resolution_text", "resolution_code", "row_hash"]},
    # Postgres serving store
    "pg.gold.subscriber_anomalies": {"engine": PG, "schema": "gold", "table": "subscriber_anomalies", "group": "Serving · gold mirror", "order_by": "detected_ts",
        "prod": "SQL warehouse / Lakebase synced table", "columns": ["subscriber_id", "anomaly_type", "txn_ids", "detected_ts", "method", "score"]},
    "pg.gold.kb_tickets": {"engine": PG, "schema": "gold", "table": "kb_tickets", "group": "Serving · gold mirror", "order_by": None,
        "prod": "SQL warehouse / Lakebase synced table", "columns": ["ticket_id", "subscriber_id", "category", "plan_type", "resolution_code"]},
    "pg.ref.plans": {"engine": PG, "schema": "ref", "table": "plans", "group": "Serving · reference", "order_by": None,
        "prod": "UC table main.ref.plans", "columns": ["plan_id", "name", "plan_type", "price", "validity_days", "data_gb"]},
    "pg.ref.offers": {"engine": PG, "schema": "ref", "table": "offers", "group": "Serving · reference", "order_by": None,
        "prod": "UC table main.ref.offers", "columns": ["offer_id", "name", "offer_type", "price", "benefit"]},
    "pg.gold.copilot_feedback": {"engine": PG, "schema": "gold", "table": "copilot_feedback", "group": "Serving · feedback + audit", "order_by": "created_ts",
        "prod": "Delta table main.gold.copilot_feedback", "columns": ["request_id", "ticket_text", "suggestion_json", "agent_action", "edited_text", "created_ts"]},
    "pg.audit.requests": {"engine": PG, "schema": "audit", "table": "requests", "group": "Serving · feedback + audit", "order_by": "created_ts",
        "prod": "Governed Delta audit table", "columns": ["request_id", "created_ts", "subscriber_id", "provider", "model", "prompt_version", "input_tokens", "output_tokens", "cached_tokens", "cost_usd", "latency_ms", "outcome"]},
    "pg.audit.tool_calls": {"engine": PG, "schema": "audit", "table": "tool_calls", "group": "Serving · feedback + audit", "order_by": "created_ts",
        "prod": "Governed Delta audit table", "columns": ["request_id", "step", "tool_name", "arguments", "is_error", "latency_ms", "created_ts"]},
    "pg.audit.briefings": {"engine": PG, "schema": "audit", "table": "briefings", "group": "Serving · feedback + audit", "order_by": "created_ts",
        "prod": "Governed Delta audit table", "columns": ["briefing_id", "week", "status", "docx_path", "pptx_path", "number_check_passed", "approved_by", "created_ts"]},
    "pg.meta.dq_results": {"engine": PG, "schema": "meta", "table": "dq_results", "group": "Meta · DQ + lineage", "order_by": "checked_ts",
        "prod": "DLT expectations / Lakehouse Monitoring", "columns": ["run_id", "table_name", "check_name", "passed", "failing_rows", "checked_ts"]},
    "pg.meta.lineage": {"engine": PG, "schema": "meta", "table": "lineage", "group": "Meta · DQ + lineage", "order_by": "created_ts",
        "prod": "Unity Catalog lineage", "columns": ["target_table", "source_tables", "job_run_id", "delta_version", "created_ts"]},
    "pg.meta.ground_truth": {"engine": PG, "schema": "meta", "table": "ground_truth", "group": "Meta · DQ + lineage", "order_by": None,
        "prod": "Labelled audit sample (eval only)", "columns": ["ticket_id", "category", "resolution_code", "evidence_txn_ids"]},
    # Elasticsearch
    "es.kb_tickets": {"engine": ES, "index": "kb_tickets", "group": "Elasticsearch", "sort": None,
        "prod": "Vector Search index on gold.kb_tickets",
        "columns": ["ticket_id", "category", "plan_type", "resolution_code", "text", "resolution_text", "embedding"]},
    "es.ledger": {"engine": ES, "index": "ledger", "group": "Elasticsearch", "sort": "txn_ts",
        "prod": "SQL warehouse / online table", "columns": _LEDGER},
    # MLflow
    "mlflow.models": {"engine": ML, "kind": "models", "group": "MLflow", "prod": "UC model registry",
        "columns": ["name", "aliases", "latest_version", "last_updated"]},
    "mlflow.runs": {"engine": ML, "kind": "runs", "group": "MLflow", "prod": "Managed MLflow experiments",
        "columns": ["experiment", "run_name", "status", "start_time", "metrics", "params"]},
}

DATASETS = ["silver_ready", "gold_published", "kb_ready", "champion_registered"]

LANES = [
    {"id": "offline", "row": 0, "span": 1, "name": "Offline pipelines", "hint": "Airflow → PySpark / Python tasks"},
    {"id": "stores", "row": 1, "span": 1, "name": "Shared stores", "hint": "written offline · read online"},
    {"id": "online", "row": 2, "span": 1, "name": "Online request path", "hint": "CX agent → API → hand-written Claude tool loop"},
    {"id": "ai", "row": 3, "span": 1, "name": "Models, guardrails + batch AI", "hint": "shared LLM layer · eval · briefing"},
]


# ── Code behind each box (the viewer's Code tab). "path#symbol" highlights that function. ──
CODE = {
    "orchestrator": ["dags/common.py", "docker-compose.yml", "docker/airflow-entrypoint.sh"],
    "sources": ["data_gen/generate.py", "data_gen/templates.py"],
    "landing": ["data_gen/generate.py#main"],
    "spark_bronze": ["spark_jobs/bronze.py#run"],
    "spark_silver": ["spark_jobs/silver.py#merge", "spark_jobs/dq.py", "app/pii.py"],
    "spark_gold": ["spark_jobs/gold.py#RULES", "spark_jobs/gold.py#iforest"],
    "publish": ["spark_jobs/publish_serving.py#to_pg", "spark_jobs/publish_serving.py#ledger_to_es"],
    "kb_build": ["spark_jobs/curate_kb.py", "pipelines/build_kb.py#select"],
    "training": ["pipelines/train_classifier.py#train"],
    "audit": ["app/audit.py#write", "sql/init/01_init.sql"],
    "observability": ["app/audit.py#trace"],
    "lakehouse": ["spark_jobs/common.py#get_spark"],
    "serving": ["sql/init/01_init.sql"],
    "search": ["common_es.py"],
    "registry": ["pipelines/train_classifier.py#register"],
    "cx_ui": ["ui/console/console.js#renderResult", "ui/console/flow.js#flowModel", "ui/console/console.js#run", "app/main.py#customer", "app/main.py#queue"],
    "api": ["app/main.py"],
    "agent": ["app/agent.py#tool_loop", "app/agent.py#suggest", "app/prompts/v1/system.md"],
    "classifier": ["app/classifier.py#classify"],
    "mcp_client": ["app/mcp_server.py"],
    "tools": ["app/tools.py", "app/tool_schemas.py"],
    "retrieval": ["app/retrieval.py#search"],
    "llm": ["app/llm.py", "app/llm_claude.py#ClaudeAdapter", "app/llm_openai.py#OpenAICompatAdapter"],
    "guardrails": ["app/guardrails.py#screen", "app/guardrails.py#check_citations"],
    "evaluation": ["pipelines/evaluate.py#compute", "pipelines/evaluate.py#judge", "eval/golden_set.jsonl", "tests/test_eval_gate.py"],
    "briefing": ["briefing/generate_briefing.py#inputs", "briefing/generate_briefing.py#write", "briefing/generate_briefing.py#number_check",
                 "app/prompts/v1/briefing_subagent.md", "app/prompts/v1/briefing_orchestrator.md"],
}


def spec(public_urls: dict, llm: dict) -> dict:
    return {
        "lanes": LANES,
        "nodes": NODES,
        "edges": [{"from": a, "to": b, "label": l, "kind": k} for a, b, l, k in EDGES],
        "dags": DAGS,
        "datasets": DATASETS,
        "data_sources": DATA_SOURCES,
        "links": public_urls,
        "llm": llm,
    }
