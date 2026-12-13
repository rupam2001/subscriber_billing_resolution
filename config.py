"""All settings, read from the environment (see .env.example). One place for ports, URLs and names.

Two kinds of URL exist for each service:
  *_URL         how containers reach the service (Compose service names)
  *_PUBLIC_URL  how your browser reaches it (localhost + host port)
"""
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


# ── Host ports (what you type in the browser) ────────────────────────────────
AIRFLOW_PORT = int(_env("AIRFLOW_PORT", "8081"))   # 8080 is often taken by other Airflow installs
KIBANA_PORT = int(_env("KIBANA_PORT", "5601"))
MLFLOW_PORT = int(_env("MLFLOW_PORT", "5001"))     # 5000 is taken by macOS AirPlay Receiver
API_PORT = int(_env("API_PORT", "8000"))
UI_PORT = int(_env("UI_PORT", "8501"))
VIEWER_PORT = int(_env("VIEWER_PORT", "8090"))
LANGFUSE_PORT = int(_env("LANGFUSE_PORT", "3030"))  # 3000/3001 are often taken by local dev servers
ES_PORT = int(_env("ES_PORT", "9200"))
PG_PORT = int(_env("PG_PORT", "5432"))

# ── Internal URLs (container to container) ───────────────────────────────────
AIRFLOW_URL = _env("AIRFLOW_URL", "http://airflow:8080")
KIBANA_URL = _env("KIBANA_URL", "http://kibana:5601")
MLFLOW_URL = _env("MLFLOW_URL", "http://mlflow:5000")
API_URL = _env("API_URL", "http://api:8000")
UI_URL = _env("UI_URL", "http://api:8000")   # the CX console is served by the API (/console)
ES_URL = _env("ES_URL", "http://elasticsearch:9200")
LANGFUSE_URL = _env("LANGFUSE_URL", "http://langfuse:3000")

# ── Public URLs (browser links) ──────────────────────────────────────────────
AIRFLOW_PUBLIC_URL = _env("AIRFLOW_PUBLIC_URL", f"http://localhost:{AIRFLOW_PORT}")
KIBANA_PUBLIC_URL = _env("KIBANA_PUBLIC_URL", f"http://localhost:{KIBANA_PORT}")
MLFLOW_PUBLIC_URL = _env("MLFLOW_PUBLIC_URL", f"http://localhost:{MLFLOW_PORT}")
API_PUBLIC_URL = _env("API_PUBLIC_URL", f"http://localhost:{API_PORT}")
UI_PUBLIC_URL = _env("UI_PUBLIC_URL", f"http://localhost:{UI_PORT}")
VIEWER_PUBLIC_URL = _env("VIEWER_PUBLIC_URL", f"http://localhost:{VIEWER_PORT}")
LANGFUSE_PUBLIC_URL = _env("LANGFUSE_PUBLIC_URL", f"http://localhost:{LANGFUSE_PORT}")

# ── Airflow REST API (basic auth) ────────────────────────────────────────────
AIRFLOW_USER = _env("AIRFLOW_USER", "admin")
AIRFLOW_PASSWORD = _env("AIRFLOW_PASSWORD", "admin")

# ── Postgres warehouse ───────────────────────────────────────────────────────
PG_HOST = _env("PG_HOST", "postgres")
PG_INTERNAL_PORT = int(_env("PG_INTERNAL_PORT", "5432"))
WAREHOUSE_DB = _env("WAREHOUSE_DB", "warehouse")
WAREHOUSE_USER = _env("WAREHOUSE_USER", "warehouse")
WAREHOUSE_PASSWORD = _env("WAREHOUSE_PASSWORD", "warehouse")
# Read-only role used by the viewer (SELECT on every warehouse schema, nothing else)
VIEWER_PG_USER = _env("VIEWER_PG_USER", "viewer_ro")
VIEWER_PG_PASSWORD = _env("VIEWER_PG_PASSWORD", "viewer_ro")
# Read-only role used by the agent's tools (SELECT on gold + ref only)
COPILOT_PG_USER = _env("COPILOT_PG_USER", "copilot_ro")
COPILOT_PG_PASSWORD = _env("COPILOT_PG_PASSWORD", "copilot_ro")

# ── LLM (provider-agnostic adapters, TRD §6) ─────────────────────────────────
# claude | openai | gemini | local   (local = LM Studio / Ollama, OpenAI-compatible)
LLM_PROVIDER = _env("LLM_PROVIDER", "local")
MODEL_FAST = _env("MODEL_FAST", "claude-haiku-5-5")    # classification, injection screen, subagents
MODEL_MAIN = _env("MODEL_MAIN", "claude-sonnet-5-5")   # tool loop answer, briefing orchestrator
ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = _env("OPENAI_API_KEY", "")
GEMINI_API_KEY = _env("GEMINI_API_KEY", "")
LOCAL_LLM_BASE_URL = _env("LOCAL_LLM_BASE_URL", "http://host.docker.internal:1234/v1")  # LM Studio
LOCAL_LLM_MODEL = _env("LOCAL_LLM_MODEL", "auto")      # auto = first model the server lists

# Agent loop ceilings (per request)
AGENT_MAX_STEPS = int(_env("AGENT_MAX_STEPS", "4"))
AGENT_MAX_INPUT_TOKENS = int(_env("AGENT_MAX_INPUT_TOKENS", "20000"))
AGENT_MAX_COST_USD = float(_env("AGENT_MAX_COST_USD", "0.05"))
LLM_MAX_RETRIES = int(_env("LLM_MAX_RETRIES", "3"))
LLM_TIMEOUT_S = float(_env("LLM_TIMEOUT_S", "120"))
# On HTTP 429 wait for the provider's retry delay (free tiers allow ~10 requests/min) and try again;
# a delay longer than the max wait means a daily quota is used up, so fail at once instead of hanging.
LLM_RATE_LIMIT_RETRIES = int(_env("LLM_RATE_LIMIT_RETRIES", "6"))
LLM_RATE_LIMIT_MAX_WAIT_S = float(_env("LLM_RATE_LIMIT_MAX_WAIT_S", "90"))
# Claude only: on a safety decline, re-run the request on a fallback model inside the same call
CLAUDE_FALLBACKS = _env("CLAUDE_FALLBACKS", "true").lower() == "true"

# USD per 1M tokens: (input, output, cache read, cache write 5-min). Unknown models (local) cost 0.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    # Gemini paid-tier list prices (USD / 1M tokens); a free-tier key is billed $0, so these are "what it would cost"
    "gemini-2.5-flash": (0.30, 2.50, 0.03, 0.0),
    "gemini-2.5-flash-lite": (0.10, 0.40, 0.01, 0.0),
}

# ── Langfuse (self-hosted tracing) ───────────────────────────────────────────
# ── Evaluation ───────────────────────────────────────────────────────────────
# 0 = full sets. Otherwise the end-to-end eval runs on a stratified sample of this many golden cases
# (plus a proportional share of injection/refusal cases); classifier and retrieval layers always use all 200.
EVAL_SAMPLE = int(_env("EVAL_SAMPLE", "0"))
EVAL_API_URL = _env("EVAL_API_URL", "http://api:8000")

LANGFUSE_PUBLIC_KEY = _env("LANGFUSE_PUBLIC_KEY", "pk-lf-local")
LANGFUSE_SECRET_KEY = _env("LANGFUSE_SECRET_KEY", "sk-lf-local")

# ── Lakehouse / Spark ────────────────────────────────────────────────────────
LAKEHOUSE_DIR = _env("LAKEHOUSE_DIR", str(REPO / "lakehouse"))
DATA_DIR = _env("DATA_DIR", str(REPO / "data"))
SPARK_DRIVER_MEMORY = _env("SPARK_DRIVER_MEMORY", "1g")

# ── Retrieval models ─────────────────────────────────────────────────────────
EMBED_MODEL = _env("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
RERANK_MODEL = _env("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
CLASSIFIER_NAME = _env("CLASSIFIER_NAME", "ticket-classifier")
RETRIEVE_K = 20             # BM25 and kNN candidates each
RRF_K = 60                  # Reciprocal Rank Fusion constant
CATEGORY_FILTER_MIN_CONF = 0.6
TOP_K = 5                   # tickets kept after rerank

# ── Misc ─────────────────────────────────────────────────────────────────────
SEED = int(_env("SEED", "42"))
PROMPT_VERSION = _env("PROMPT_VERSION", "v1")
