"""System map viewer: architecture, DAGs (live state + trigger) and data previews.

Run:  python -m viewer.server        (or the `viewer` Compose service)

Read-only by design, except one action: triggering a DAG run through the Airflow REST API.
Data previews only touch sources whitelisted in architecture.DATA_SOURCES.
"""
import asyncio
import datetime as dt
import logging
import re
import time
from decimal import Decimal
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import config
from viewer import architecture as arch
from viewer import code_browser

log = logging.getLogger("viewer")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

STATIC = Path(__file__).parent / "static"
SUBSCRIBER_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
TIMEOUT = httpx.Timeout(2.5, connect=1.5)
AIRFLOW_AUTH = (config.AIRFLOW_USER, config.AIRFLOW_PASSWORD)
DAG_IDS = {d["id"] for d in arch.DAGS}

app = FastAPI(title="Billing Copilot · System Map", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(code_browser.router)

PUBLIC_LINKS = {
    "airflow": config.AIRFLOW_PUBLIC_URL,
    "kibana": config.KIBANA_PUBLIC_URL,
    "mlflow": config.MLFLOW_PUBLIC_URL,
    "api": config.API_PUBLIC_URL + "/docs",
    "ui": config.UI_PUBLIC_URL,
    "langfuse": config.LANGFUSE_PUBLIC_URL,
}
LLM_INFO = {
    "provider": config.LLM_PROVIDER,
    "fast": config.LOCAL_LLM_MODEL if config.LLM_PROVIDER == "local" else config.MODEL_FAST,
    "main": config.LOCAL_LLM_MODEL if config.LLM_PROVIDER == "local" else config.MODEL_MAIN,
}


# ── helpers ───────────────────────────────────────────────────────────────────
def _jsonable(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (bytes, memoryview)):
        return "<binary>"
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def _pg_connect():
    import psycopg  # imported lazily so the viewer starts even without the driver
    return psycopg.connect(
        host=config.PG_HOST, port=config.PG_INTERNAL_PORT, dbname=config.WAREHOUSE_DB,
        user=config.VIEWER_PG_USER, password=config.VIEWER_PG_PASSWORD, connect_timeout=2,
    )


def _friendly(e: Exception) -> str:
    msg = str(e)
    if "Name or service not known" in msg or "nodename nor servname" in msg:
        return "service not running (no such container yet)"
    if "All connection attempts failed" in msg or "Connection refused" in msg:
        return "not reachable (connection refused)"
    return type(e).__name__ + (f": {msg}" if msg else "")


async def _timed(coro):
    t = time.perf_counter()
    try:
        ok, detail = await coro
    except Exception as e:  # any failure = service down, keep the reason short
        ok, detail = False, _friendly(e)
    return {"ok": ok, "detail": str(detail)[:160], "ms": round((time.perf_counter() - t) * 1000)}


# ── status probes ─────────────────────────────────────────────────────────────
async def _probe_http(client, url, check=lambda r: (r.status_code < 400, f"HTTP {r.status_code}"), **kw):
    r = await client.get(url, **kw)
    return check(r)


async def _probe_postgres():
    def run():
        with _pg_connect() as c:
            return True, c.execute("select version()").fetchone()[0].split(",")[0]
    return await asyncio.to_thread(run)


def _airflow_check(r):
    if r.status_code >= 400:
        return False, f"HTTP {r.status_code}"
    j = r.json()
    sched = j.get("scheduler", {}).get("status")
    return sched == "healthy", f"scheduler {sched}, metadb {j.get('metadatabase', {}).get('status')}"


def _es_check(r):
    j = r.json()
    return j.get("status") in ("green", "yellow"), f"cluster {j.get('status')}, {j.get('number_of_nodes')} node(s)"


def _kibana_check(r):
    if r.status_code >= 400:
        return False, f"HTTP {r.status_code}"
    lvl = r.json().get("status", {}).get("overall", {}).get("level")
    return lvl == "available", f"overall {lvl}"


def _models_check(r):
    """Works for OpenAI-compatible (LM Studio, OpenAI), Anthropic and Gemini model lists."""
    if r.status_code in (401, 403):
        return False, f"API key rejected (HTTP {r.status_code})"
    if r.status_code >= 400:
        return False, f"HTTP {r.status_code}"
    j = r.json()
    ids = [m.get("id") or m.get("name", "").split("/")[-1] for m in j.get("data", j.get("models", []))]
    if not ids:
        return False, "server up, no model loaded"
    return True, f"{len(ids)} models available"


async def _probe_llm(client):
    """Free model-list call for the configured provider (no tokens spent). Cached 60 s by the caller."""
    p = config.LLM_PROVIDER
    if p == "local":
        return await _probe_http(client, f"{config.LOCAL_LLM_BASE_URL.rstrip('/')}/models", _models_check)
    if p == "claude":
        if not config.ANTHROPIC_API_KEY:
            return False, "ANTHROPIC_API_KEY not set"
        return await _probe_http(client, "https://api.anthropic.com/v1/models", _models_check,
                                 headers={"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"})
    if p == "openai":
        if not config.OPENAI_API_KEY:
            return False, "OPENAI_API_KEY not set"
        return await _probe_http(client, "https://api.openai.com/v1/models", _models_check,
                                 headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"})
    if p == "gemini":
        if not config.GEMINI_API_KEY:
            return False, "GEMINI_API_KEY not set"
        return await _probe_http(client, "https://generativelanguage.googleapis.com/v1beta/models", _models_check,
                                 headers={"x-goog-api-key": config.GEMINI_API_KEY})
    return False, f"unknown LLM_PROVIDER '{p}'"


def _langfuse_check(r):
    return r.status_code < 400, f"HTTP {r.status_code}" + (f", {r.json().get('version', '')}" if r.status_code < 400 else "")


_status_cache = {"t": 0.0, "data": None}
_llm_cache = {"t": 0.0, "data": None}


@app.get("/api/status")
async def status():
    if _status_cache["data"] and time.time() - _status_cache["t"] < 3:
        return _status_cache["data"]
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        probes = {
            "postgres": _probe_postgres(),
            "elasticsearch": _probe_http(c, f"{config.ES_URL}/_cluster/health", _es_check),
            "kibana": _probe_http(c, f"{config.KIBANA_URL}/api/status", _kibana_check),
            "airflow": _probe_http(c, f"{config.AIRFLOW_URL}/health", _airflow_check),
            "mlflow": _probe_http(c, f"{config.MLFLOW_URL}/health"),
            "api": _probe_http(c, f"{config.API_URL}/health"),
            "ui": _probe_http(c, f"{config.UI_URL}/_stcore/health"),
            "langfuse": _probe_http(c, f"{config.LANGFUSE_URL}/api/public/health", _langfuse_check),
            "lmstudio": _probe_http(c, f"{config.LOCAL_LLM_BASE_URL.rstrip('/')}/models", _models_check),
        }
        refresh_llm = not _llm_cache["data"] or time.time() - _llm_cache["t"] > 60
        if refresh_llm:
            probes["llm"] = _probe_llm(c)
        results = await asyncio.gather(*(_timed(p) for p in probes.values()))
    data = dict(zip(probes.keys(), results))
    if refresh_llm:
        _llm_cache.update(t=time.time(), data=data["llm"])
    data["llm"] = {**_llm_cache["data"], "provider": config.LLM_PROVIDER}
    _status_cache.update(t=time.time(), data=data)
    return data


# ── architecture spec ─────────────────────────────────────────────────────────
@app.get("/api/architecture")
def architecture():
    out = arch.spec(PUBLIC_LINKS, LLM_INFO)
    out["task_code"] = code_browser.task_code()
    out["node_code"] = code_browser.node_code(arch.CODE)
    return out


# ── Airflow ───────────────────────────────────────────────────────────────────
async def _af(client, method, path, **kw):
    r = await client.request(method, f"{config.AIRFLOW_URL}/api/v1{path}", auth=AIRFLOW_AUTH, **kw)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


async def _dag_state(client, dag_id):
    dag = await _af(client, "GET", f"/dags/{dag_id}")
    if dag is None:
        return {"deployed": False}
    runs = await _af(client, "GET", f"/dags/{dag_id}/dagRuns", params={"order_by": "-execution_date", "limit": 8}) or {}
    runs = [
        {"run_id": r["dag_run_id"], "state": r["state"], "start": r.get("start_date"), "end": r.get("end_date"),
         "type": r.get("run_type")}
        for r in runs.get("dag_runs", [])
    ]
    tasks = {}
    if runs:
        ti = await _af(client, "GET", f"/dags/{dag_id}/dagRuns/{runs[0]['run_id']}/taskInstances") or {}
        tasks = {t["task_id"]: {"state": t["state"], "try": t.get("try_number"), "duration": t.get("duration")}
                 for t in ti.get("task_instances", [])}
    return {"deployed": True, "paused": dag.get("is_paused"), "runs": runs, "tasks": tasks}


@app.get("/api/dags")
async def dags():
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        try:
            states = await asyncio.gather(*(_dag_state(c, d) for d in DAG_IDS))
        except Exception as e:
            return {"reachable": False, "error": type(e).__name__, "dags": {}}
    return {"reachable": True, "dags": dict(zip(DAG_IDS, states))}


@app.post("/api/dags/{dag_id}/trigger")
async def trigger(dag_id: str):
    if dag_id not in DAG_IDS:
        raise HTTPException(404, "unknown DAG")
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as c:
        try:
            dag = await _af(c, "GET", f"/dags/{dag_id}")
            if dag is None:
                raise HTTPException(409, f"{dag_id} is not deployed in Airflow yet")
            if dag.get("is_paused"):
                await _af(c, "PATCH", f"/dags/{dag_id}", json={"is_paused": False})
            run = await _af(c, "POST", f"/dags/{dag_id}/dagRuns", json={"conf": {}, "note": "triggered from system map"})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Airflow not reachable: {type(e).__name__}")
    log.info("triggered %s run %s", dag_id, run["dag_run_id"])
    return {"run_id": run["dag_run_id"], "state": run["state"]}


# ── data previews ─────────────────────────────────────────────────────────────
def _pg_preview(src, subscriber_id, limit):
    from psycopg import sql
    tbl = sql.Identifier(src["schema"], src["table"])
    where, params = sql.SQL(""), []
    if subscriber_id and "subscriber_id" in src["columns"]:
        where, params = sql.SQL(" WHERE subscriber_id = %s"), [subscriber_id]
    order = sql.SQL(" ORDER BY {} DESC").format(sql.Identifier(src["order_by"])) if src.get("order_by") else sql.SQL("")
    with _pg_connect() as c, c.cursor() as cur:
        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(tbl) + where, params)
        total = cur.fetchone()[0]
        cur.execute(sql.SQL("SELECT * FROM {}").format(tbl) + where + order + sql.SQL(" LIMIT %s"), params + [limit])
        cols = [d.name for d in cur.description]
        rows = [[_jsonable(v) for v in r] for r in cur.fetchall()]
    return {"columns": cols, "rows": rows, "total": total}


def _delta_path(src) -> Path:
    return Path(config.LAKEHOUSE_DIR) / src["path"]


def _delta_preview(src, subscriber_id, limit):
    import pyarrow.compute as pc
    from deltalake import DeltaTable
    path = _delta_path(src)
    if not (path / "_delta_log").exists():
        raise LookupError(f"Delta table not written yet ({src['path']})")
    dt_ = DeltaTable(str(path))
    ds = dt_.to_pyarrow_dataset()
    flt = (pc.field("subscriber_id") == subscriber_id) if subscriber_id and "subscriber_id" in ds.schema.names else None
    total = ds.count_rows(filter=flt)
    tbl = ds.to_table(filter=flt)
    if src.get("order_by") and src["order_by"] in tbl.column_names:
        tbl = tbl.sort_by([(src["order_by"], "descending")])
    tbl = tbl.slice(0, limit)
    cols = tbl.column_names
    rows = [[_jsonable(r[c]) for c in cols] for r in tbl.to_pylist()]
    return {"columns": cols, "rows": rows, "total": total, "delta_version": dt_.version()}


def _delta_history(src, limit=20):
    from deltalake import DeltaTable
    path = _delta_path(src)
    if not (path / "_delta_log").exists():
        raise LookupError(f"Delta table not written yet ({src['path']})")
    out = []
    for h in DeltaTable(str(path)).history(limit):
        ts = h.get("timestamp")
        out.append({
            "version": h.get("version"),
            "timestamp": dt.datetime.fromtimestamp(ts / 1000).isoformat(timespec="seconds") if ts else None,
            "operation": h.get("operation"),
            "parameters": h.get("operationParameters"),
            "metrics": h.get("operationMetrics"),
        })
    return out


def _short_vec(v):
    if isinstance(v, list) and len(v) > 6 and all(isinstance(x, (int, float)) for x in v):
        return "[" + ", ".join(f"{x:.3f}" for x in v[:4]) + f", … {len(v)} dims]"
    return v


async def _es_preview(src, subscriber_id, limit):
    idx = src["index"]
    query = {"term": {"subscriber_id": subscriber_id}} if subscriber_id and "subscriber_id" in src["columns"] else {"match_all": {}}
    body = {"size": limit, "query": query, "track_total_hits": True}
    if src.get("sort"):
        body["sort"] = [{src["sort"]: {"order": "desc", "unmapped_type": "date"}}]
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.post(f"{config.ES_URL}/{idx}/_search", json=body)
        if r.status_code == 404:
            raise LookupError(f"index '{idx}' does not exist yet")
        r.raise_for_status()
        hits = r.json()["hits"]
    docs = [h["_source"] for h in hits["hits"]]
    cols = list(dict.fromkeys(src["columns"] + [k for d in docs for k in d]))
    rows = [[_jsonable(_short_vec(d.get(k))) for k in cols] for d in docs]
    return {"columns": cols, "rows": rows, "total": hits["total"]["value"]}


async def _mlflow_preview(src, limit):
    base = f"{config.MLFLOW_URL}/api/2.0/mlflow"
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        if src["kind"] == "models":
            r = await c.get(f"{base}/registered-models/search", params={"max_results": limit})
            r.raise_for_status()
            models = r.json().get("registered_models", [])
            rows = [[m["name"], ", ".join(f"{a['alias']}→v{a['version']}" for a in m.get("aliases", [])),
                     max((v["version"] for v in m.get("latest_versions", [])), default=None),
                     dt.datetime.fromtimestamp(m["last_updated_timestamp"] / 1000).isoformat(timespec="seconds")]
                    for m in models]
            return {"columns": src["columns"], "rows": rows, "total": len(rows)}
        r = await c.post(f"{base}/experiments/search", json={"max_results": 50})
        r.raise_for_status()
        exps = {e["experiment_id"]: e["name"] for e in r.json().get("experiments", [])}
        r = await c.post(f"{base}/runs/search", json={"experiment_ids": list(exps), "max_results": limit,
                                                      "order_by": ["attributes.start_time DESC"]})
        r.raise_for_status()
        rows = []
        for run in r.json().get("runs", []):
            i, d = run["info"], run.get("data", {})
            rows.append([exps.get(i["experiment_id"]), i.get("run_name"), i.get("status"),
                         dt.datetime.fromtimestamp(i["start_time"] / 1000).isoformat(timespec="seconds"),
                         {m["key"]: round(m["value"], 4) for m in d.get("metrics", [])},
                         {p["key"]: p["value"] for p in d.get("params", [])}])
        return {"columns": src["columns"], "rows": rows, "total": len(rows)}


@app.get("/api/data/{source_id}")
async def data(source_id: str, subscriber_id: str | None = None, limit: int = Query(50, ge=1, le=200)):
    src = arch.DATA_SOURCES.get(source_id)
    if not src:
        raise HTTPException(404, "unknown data source")
    if subscriber_id and not SUBSCRIBER_RE.match(subscriber_id):
        raise HTTPException(400, "invalid subscriber_id")
    try:
        if src["engine"] == arch.PG:
            res = await asyncio.to_thread(_pg_preview, src, subscriber_id, limit)
        elif src["engine"] == arch.DL:
            res = await asyncio.to_thread(_delta_preview, src, subscriber_id, limit)
        elif src["engine"] == arch.ES:
            res = await _es_preview(src, subscriber_id, limit)
        else:
            res = await _mlflow_preview(src, limit)
        return {"ok": True, **res}
    except Exception as e:
        return {"ok": False, "error": _friendly(e)[:300], "columns": src["columns"], "rows": [], "total": None}


@app.get("/api/delta-history/{source_id}")
async def delta_history(source_id: str):
    src = arch.DATA_SOURCES.get(source_id)
    if not src or src["engine"] != arch.DL:
        raise HTTPException(404, "not a Delta source")
    try:
        return {"ok": True, "history": await asyncio.to_thread(_delta_history, src)}
    except Exception as e:
        return {"ok": False, "error": _friendly(e)[:300], "history": []}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("viewer.server:app", host="0.0.0.0", port=config.VIEWER_PORT, reload=False)
