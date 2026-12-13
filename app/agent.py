"""The copilot request flow (TRD §6): mask → screen + classify → retrieve → bounded tool loop → guardrails → audit.

The tool loop is written by hand so every step is visible:
  - at most AGENT_MAX_STEPS model calls; also stops at AGENT_MAX_INPUT_TOKENS or AGENT_MAX_COST_USD,
  - several tool calls in one turn run in parallel,
  - a failing tool goes back to the model as an is_error result (the model can correct its arguments),
  - hitting a ceiling returns a safe "needs human review" answer instead of guessing.
"""
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import config
from app import audit, classifier, guardrails, llm, retrieval, tools
from app.pii import mask
from app.schemas import Suggestion, output_schema
from app.tool_schemas import TOOL_SCHEMAS

SYSTEM = (config.REPO / "app/prompts" / config.PROMPT_VERSION / "system.md").read_text()
SUGGESTION_SCHEMA = output_schema(Suggestion)
POOL = ThreadPoolExecutor(max_workers=8)


def safe_answer(reason: str) -> Suggestion:
    return Suggestion(resolution_code="EXPLAIN_BILL", summary=f"No automatic suggestion: {reason}. Please review manually.",
                      steps=["Review the subscriber's ledger and anomalies by hand."], citations=[], confidence=0.0,
                      needs_human_review=True)


def refusal() -> Suggestion:
    return Suggestion(resolution_code="REFUSED", summary=guardrails.REFUSAL_MESSAGE, steps=[], citations=[],
                      confidence=1.0, needs_human_review=False)


class Timeline:
    """Every step of one request with its start offset and duration (ms from request start), for the UI's flow view."""
    def __init__(self, t0: float) -> None:
        self.t0, self.events = t0, []

    def ms(self, t: float) -> int:
        return int((t - self.t0) * 1000)

    def add(self, kind: str, name: str, start: float, end: float, **detail) -> None:
        self.events.append({"kind": kind, "name": name, "start_ms": self.ms(start), "ms": int((end - start) * 1000), **detail})


def timed(fn, *args):
    """Run fn in a pool thread and also return when it started and ended (parallel steps get their own times)."""
    start = time.perf_counter()
    out = fn(*args)
    return out, start, time.perf_counter()


def run_tool(name: str, args: dict, subscriber_id: str, as_of: str | None) -> tuple[object, bool]:
    fn = tools.TOOLS.get(name)
    if fn is None:
        return f"unknown tool {name!r}", True
    args = {k: v for k, v in args.items() if v not in ("", None)}       # schema uses "" for "not set"
    if name in tools.AS_OF_TOOLS:
        args["as_of"] = as_of
    if args.get("subscriber_id") not in (None, subscriber_id):
        return f"access denied: this request is about {subscriber_id} only", True
    try:
        return fn(**args), False
    except (tools.ToolError, TypeError, ValueError) as e:
        return str(e), True
    except Exception as e:  # noqa: BLE001 - backend failure, the model is told and can carry on
        return f"tool backend error: {type(e).__name__}", True


def first_message(subscriber_id: str, complaint: str, cls: dict, tickets: list[dict]) -> str:
    kb = "\n".join(f"- {t['ticket_id']} [{t['category']} → {t['resolution_code']}] complaint: {t['complaint_text']} | "
                   f"resolution: {t['resolution_text']}" for t in tickets) or "- (none found)"
    return (f"Subscriber: {subscriber_id}\n\n{guardrails.wrap(complaint)}\n\n"
            f"Classifier: {cls['category']} (confidence {cls['confidence']})\n\n"
            f"Similar resolved tickets:\n{kb}\n\n"
            "Check the ledger and anomalies with the tools, then answer with the JSON.")


def tool_loop(subscriber_id: str, complaint: str, cls: dict, tickets: list[dict], as_of: str | None, tl: Timeline | None = None):
    """Returns (suggestion | None, tool_calls, usage, outcome, extra ticket ids seen, model)."""
    tl = tl or Timeline(time.perf_counter())

    def turn(step: int, r, start: float, label: str) -> None:
        tl.add("llm", label, start, time.perf_counter(), step=step, model=r.model,
               input_tokens=r.usage.input_tokens + r.usage.cached_tokens, output_tokens=r.usage.output_tokens,
               cost_usd=round(r.usage.cost_usd, 6), asked_for=[c.name for c in r.tool_calls])
    messages: list[dict] = [{"role": "user", "content": first_message(subscriber_id, complaint, cls, tickets)}]
    calls, usage, seen_tickets, model = [], llm.Usage(), set(), ""
    for step in range(1, config.AGENT_MAX_STEPS + 1):
        if usage.prompt_tokens > config.AGENT_MAX_INPUT_TOKENS or usage.cost_usd > config.AGENT_MAX_COST_USD:
            return None, calls, usage, "ceiling", seen_tickets, model
        t_llm = time.perf_counter()
        r = llm.chat("main", SYSTEM, messages, tools=TOOL_SCHEMAS, schema=SUGGESTION_SCHEMA, max_tokens=8000, effort="medium")
        usage.add(r.usage)
        model = r.model
        turn(step, r, t_llm, f"Model turn {step}")
        if not r.tool_calls:
            try:
                return Suggestion.model_validate(llm.parse_json(r.text)), calls, usage, "ok", seen_tickets, model
            except ValueError:
                # Local models sometimes answer in prose: one more call without tools, JSON enforced.
                messages += [{"role": "assistant", "content": r.text, "tool_calls": [], "raw": r.raw},
                             {"role": "user", "content": "Reply again with only the JSON object matching the schema."}]
                t_llm = time.perf_counter()
                r2 = llm.chat("main", SYSTEM, messages, schema=SUGGESTION_SCHEMA, max_tokens=4000, effort="low")
                usage.add(r2.usage)
                turn(step, r2, t_llm, "JSON retry")
                try:
                    return Suggestion.model_validate(llm.parse_json(r2.text)), calls, usage, "ok", seen_tickets, model
                except ValueError:
                    return None, calls, usage, "invalid_output", seen_tickets, model

        messages.append({"role": "assistant", "content": r.text, "tool_calls": r.tool_calls, "raw": r.raw})
        futures = [POOL.submit(timed, run_tool, c.name, c.arguments, subscriber_id, as_of) for c in r.tool_calls]
        for c, f in zip(r.tool_calls, futures):
            (result, is_error), t_start, t_end = f.result()
            tl.add("tool", c.name, t_start, t_end, step=step, error=is_error,
                   rows=len(result) if isinstance(result, list) else None)
            if c.name == "search_similar_tickets" and not is_error:
                seen_tickets |= {t["ticket_id"] for t in result}
            calls.append({"step": step, "name": c.name, "arguments": c.arguments, "result": result, "is_error": is_error,
                          "latency_ms": int((t_end - t_start) * 1000)})
            messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "is_error": is_error,
                             "content": result if isinstance(result, str) else json.dumps(result, default=str, ensure_ascii=False)})   # ₹, not \u20b9
        if step == config.AGENT_MAX_STEPS - 1:
            messages.append({"role": "user", "content": "Last turn: answer now with the JSON, no more tool calls."})
    return None, calls, usage, "ceiling", seen_tickets, model


def suggest(subscriber_id: str, complaint_text: str, as_of: str | None = None) -> dict:
    t0, started = time.perf_counter(), audit.now()
    request_id = uuid.uuid4().hex[:16]
    timings: dict[str, int] = {}

    def lap(name: str, t: float) -> float:
        now = time.perf_counter()
        timings[name] = int((now - t) * 1000)
        return now

    tl = Timeline(t0)
    complaint = mask(complaint_text)
    t = lap("mask", t0)
    tl.add("code", "Mask PII", t0, t, changed=complaint != complaint_text)

    fut_screen = POOL.submit(timed, guardrails.screen, subscriber_id, complaint)
    fut_cls = POOL.submit(timed, classifier.classify, complaint)
    (screen, s0, s1), ((cls, cls_usage), c0, c1) = fut_screen.result(), fut_cls.result()
    tl.add("llm", "Injection + scope screen", s0, s1, tier="fast", source=screen["source"])
    tl.add("llm" if cls["source"] == "llm" else "code", "Classify", c0, c1, tier="fast", source=cls["source"])
    usage = llm.Usage()
    usage.add(screen.pop("usage"))
    usage.add(cls_usage)
    t = lap("screen_classify", t)

    flags = {"injection": screen["injection"], "guardrail": []}
    tickets: list[dict] = []
    calls: list[dict] = []
    model = ""
    if not screen["in_scope"]:
        suggestion, outcome = refusal(), "refused"
        if screen["injection"]:   # refused, but someone tried to steer the model: a person should see it
            suggestion = suggestion.model_copy(update={"needs_human_review": True})
    else:
        category = cls["category"] if cls["confidence"] >= config.CATEGORY_FILTER_MIN_CONF else None
        tickets = retrieval.search(complaint, category)
        t_ret = t
        t = lap("retrieve", t)
        tl.add("search", "Hybrid retrieval", t_ret, t, hits=len(tickets), category_filter=category)
        try:
            suggestion, calls, loop_usage, outcome, seen, model = tool_loop(subscriber_id, complaint, cls, tickets, as_of, tl)
            usage.add(loop_usage)
        except llm.LLMRefusal as e:
            suggestion, outcome, seen = None, "model_refused", set()
            flags["guardrail"].append(str(e))
        except llm.LLMError as e:
            suggestion, outcome, seen = None, "error", set()
            flags["guardrail"].append(str(e))
        t = lap("agent_loop", t)
        if suggestion is None:
            suggestion = safe_answer({"ceiling": "step, token or cost limit reached", "invalid_output": "the model's answer was not valid JSON",
                                      "model_refused": "the model declined", "error": "the language model is unavailable"}[outcome])
        else:
            suggestion, problems = guardrails.check_citations(suggestion, subscriber_id, {x["ticket_id"] for x in tickets} | seen)
            flags["guardrail"] += problems
            if not screen.pop("model_ok", True):   # rules-only screen: off-topic text could slip through
                flags["guardrail"].append("model screen unavailable: rules-only scope check")
                problems = problems + ["screen"]
            if problems or screen["injection"]:
                suggestion = suggestion.model_copy(update={"needs_human_review": True})
        t_g = t
        t = lap("guardrails", t)
        tl.add("guard", "Guardrails", t_g, t, problems=len(flags["guardrail"]))

    try:
        info = llm.provider_info()
    except llm.LLMError:
        info = {"provider": config.LLM_PROVIDER, "model_main": ""}
    record = {
        "request_id": request_id, "subscriber_id": subscriber_id, "as_of": as_of,
        "classification": cls, "screen": screen,
        "retrieved_tickets": [{k: x[k] for k in ("ticket_id", "category", "resolution_code", "bm25_rank", "vector_rank",
                                                 "rrf_score", "rerank_score", "resolution_text")} for x in tickets],
        "tool_calls": calls, "suggestion": suggestion.model_dump(), "outcome": outcome, "flags": flags,
        "usage": {k: round(v, 6) if isinstance(v, float) else v for k, v in usage.__dict__.items()},
        "provider": info["provider"], "model": model or info["model_main"], "prompt_version": config.PROMPT_VERSION,
        "step_latency_ms": timings, "latency_ms": int((time.perf_counter() - t0) * 1000),
        "complaint_masked": complaint,
    }
    t_a = time.perf_counter()
    audit.write(record, complaint)
    tl.add("store", "Audit row", t_a, time.perf_counter())
    record["timeline"] = sorted(tl.events, key=lambda e: e["start_ms"])
    POOL.submit(audit.trace, record, complaint, started)
    return record
