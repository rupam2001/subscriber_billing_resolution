-- Runs once, on the first start of the postgres container (empty volume).
-- The default DB `warehouse` is created by POSTGRES_DB. Here: extra DBs, schemas, tables, roles.

CREATE DATABASE airflow;
CREATE DATABASE langfuse;

\connect warehouse

CREATE SCHEMA IF NOT EXISTS ref;    -- plans, offers (reference data)
CREATE SCHEMA IF NOT EXISTS gold;   -- serving mirror of the Delta gold layer + feedback
CREATE SCHEMA IF NOT EXISTS audit;  -- every request, tool call, briefing
CREATE SCHEMA IF NOT EXISTS meta;   -- ground truth (eval only), DQ results, lineage

-- ── ref ──────────────────────────────────────────────────────────────────────
CREATE TABLE ref.plans (
    plan_id       text PRIMARY KEY,
    name          text NOT NULL,
    plan_type     text NOT NULL,          -- prepaid | postpaid
    price         numeric(10,2) NOT NULL,
    validity_days int NOT NULL,
    data_gb       numeric(6,1) NOT NULL
);
CREATE TABLE ref.offers (
    offer_id   text PRIMARY KEY,
    name       text NOT NULL,
    offer_type text NOT NULL,             -- data_pack | ott_addon | cashback
    price      numeric(10,2) NOT NULL,
    benefit    text NOT NULL
);

-- ── gold (mirrored from Delta by publish_serving) ────────────────────────────
CREATE TABLE gold.subscribers (
    subscriber_id text PRIMARY KEY,
    plan_id       text NOT NULL,
    circle        text NOT NULL,
    join_date     date NOT NULL
);
CREATE TABLE gold.subscriber_anomalies (
    subscriber_id text NOT NULL,
    anomaly_type  text NOT NULL,
    txn_ids       text[] NOT NULL,
    detected_ts   timestamptz NOT NULL,
    method        text NOT NULL,          -- rule | iforest
    score         double precision NOT NULL
);
CREATE INDEX ON gold.subscriber_anomalies (subscriber_id);
CREATE TABLE gold.kb_tickets (
    ticket_id       text PRIMARY KEY,
    subscriber_id   text NOT NULL,
    category        text NOT NULL,
    plan_type       text NOT NULL,
    complaint_text  text NOT NULL,
    resolution_text text NOT NULL,
    resolution_code text NOT NULL,
    row_hash        text NOT NULL
);
CREATE TABLE gold.copilot_feedback (
    request_id      text NOT NULL,
    ticket_text     text,
    suggestion_json jsonb,
    agent_action    text NOT NULL CHECK (agent_action IN ('accepted', 'edited', 'rejected')),
    edited_text     text,
    created_ts      timestamptz NOT NULL DEFAULT now()
);

-- ── audit ────────────────────────────────────────────────────────────────────
CREATE TABLE audit.requests (
    request_id       text PRIMARY KEY,
    created_ts       timestamptz NOT NULL DEFAULT now(),
    subscriber_id    text,
    complaint_masked text,
    provider         text,
    model            text,
    prompt_version   text,
    input_tokens     int,
    output_tokens    int,
    cached_tokens    int,
    cost_usd         numeric(10,6),
    latency_ms       int,
    outcome          text,                -- ok | fallback | refused | ceiling | error
    flags            jsonb,               -- injection, needs_human_review, guardrail failures
    response_json    jsonb
);
CREATE TABLE audit.tool_calls (
    id             bigserial PRIMARY KEY,
    request_id     text NOT NULL,
    step           int NOT NULL,
    tool_name      text NOT NULL,
    arguments      jsonb,
    result_preview text,
    is_error       boolean NOT NULL DEFAULT false,
    latency_ms     int,
    created_ts     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit.briefings (
    briefing_id         text PRIMARY KEY,
    week                text NOT NULL,
    status              text NOT NULL DEFAULT 'draft',   -- draft | approved
    docx_path           text,
    pptx_path           text,
    number_check_passed boolean,
    approved_by         text,
    created_ts          timestamptz NOT NULL DEFAULT now()
);

-- ── meta ─────────────────────────────────────────────────────────────────────
CREATE TABLE meta.ground_truth (
    ticket_id        text PRIMARY KEY,
    subscriber_id    text NOT NULL,
    category         text NOT NULL,
    resolution_code  text NOT NULL,
    evidence_txn_ids text[] NOT NULL,
    is_golden        boolean NOT NULL DEFAULT false
);
CREATE TABLE meta.dq_results (
    run_id       text NOT NULL,
    table_name   text NOT NULL,
    check_name   text NOT NULL,
    passed       boolean NOT NULL,
    failing_rows bigint NOT NULL,
    checked_ts   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE meta.lineage (
    target_table  text NOT NULL,
    source_tables text[] NOT NULL,
    job_run_id    text NOT NULL,
    delta_version bigint,
    created_ts    timestamptz NOT NULL DEFAULT now()
);

-- ── roles (local version of Unity Catalog grants) ────────────────────────────
-- copilot_ro: what the agent's tools may read. Nothing else: no meta (ground truth), no audit.
CREATE ROLE copilot_ro LOGIN PASSWORD 'copilot_ro';
GRANT CONNECT ON DATABASE warehouse TO copilot_ro;
GRANT USAGE ON SCHEMA gold, ref TO copilot_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA gold, ref TO copilot_ro;
REVOKE SELECT ON gold.copilot_feedback FROM copilot_ro;

-- viewer_ro: the system map viewer reads everything, writes nothing.
CREATE ROLE viewer_ro LOGIN PASSWORD 'viewer_ro';
GRANT CONNECT ON DATABASE warehouse TO viewer_ro;
GRANT USAGE ON SCHEMA gold, ref, audit, meta TO viewer_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA gold, ref, audit, meta TO viewer_ro;
