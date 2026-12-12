"""Audit trail (Postgres audit.*) and Langfuse traces. Failures here are logged, never shown to the user."""
import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import config
from app.db import pg_writer

log = logging.getLogger("audit")


def write(record: dict, complaint_masked: str) -> None:
    try:
        u = record["usage"]
        with pg_writer() as conn:
            conn.execute(
                "INSERT INTO audit.requests (request_id, subscriber_id, complaint_masked, provider, model, prompt_version,"
                " input_tokens, output_tokens, cached_tokens, cost_usd, latency_ms, outcome, flags, response_json)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (record["request_id"], record["subscriber_id"], complaint_masked, record["provider"], record["model"],
                 record["prompt_version"], u["input_tokens"], u["output_tokens"], u["cached_tokens"], u["cost_usd"],
                 record["latency_ms"], record["outcome"], json.dumps(record["flags"]), json.dumps(record, default=str)))
            for c in record["tool_calls"]:
                conn.execute(
                    "INSERT INTO audit.tool_calls (request_id, step, tool_name, arguments, result_preview, is_error, latency_ms)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (record["request_id"], c["step"], c["name"], json.dumps(c["arguments"]),
                     json.dumps(c["result"], default=str)[:2000], c["is_error"], c["latency_ms"]))
    except Exception:  # noqa: BLE001 - audit must not break the answer
        log.exception("audit write failed for %s", record.get("request_id"))


@lru_cache
def _langfuse():
    from langfuse import Langfuse
    return Langfuse(public_key=config.LANGFUSE_PUBLIC_KEY, secret_key=config.LANGFUSE_SECRET_KEY, host=config.LANGFUSE_URL)


def trace(record: dict, complaint_masked: str, started: datetime) -> None:
    """One trace per request with a span per step (timings from record['step_latency_ms'])."""
    try:
        lf = _langfuse()
        t = lf.trace(id=record["request_id"], name="suggest", user_id=record["subscriber_id"],
                     input={"complaint": complaint_masked}, output=record.get("suggestion"),
                     metadata={k: record[k] for k in ("provider", "model", "prompt_version", "outcome", "flags")},
                     tags=[record["outcome"], config.LLM_PROVIDER])
        cursor = started
        for step, ms in record["step_latency_ms"].items():
            end = cursor + timedelta(milliseconds=ms)
            if step == "agent_loop":
                u = record["usage"]
                t.generation(name=step, model=record["model"], start_time=cursor, end_time=end,
                             usage={"input": u["input_tokens"] + u["cached_tokens"], "output": u["output_tokens"],
                                    "total_cost": u["cost_usd"]},
                             metadata={"tool_calls": [{"name": c["name"], "arguments": c["arguments"], "is_error": c["is_error"]}
                                                      for c in record["tool_calls"]]})
            else:
                t.span(name=step, start_time=cursor, end_time=end, output=record.get(step))
            cursor = end
    except Exception:  # noqa: BLE001
        log.exception("langfuse trace failed for %s", record.get("request_id"))


def now() -> datetime:
    return datetime.now(timezone.utc)
