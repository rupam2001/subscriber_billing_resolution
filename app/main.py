"""Copilot API. Phase 1 stub: /health only."""
from fastapi import FastAPI

app = FastAPI(title="Billing Resolution Copilot")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "phase": "skeleton"}
