"""Public demo: one page and a small JSON API over the same Holding the CLI uses.

    pip install -e ".[web,otel]"
    uvicorn agent_holding.web:app --port 7860

Each answer comes with what the system did to produce it: the sources it cited, the guard's decisions, the
trace of the request (one span per step, company sub-agents in parallel) and the audit events it wrote.

Limits that keep a public page safe and free to run:
  * a question is at most 400 characters; per visitor (IP) 6 questions a minute and 60 a day;
  * live answers (GEMINI_API_KEY set) are capped per day (DEMO_LIVE_DAILY_CAP, default 300); after the cap,
    or if the provider refuses, the answer comes from the offline model and says so;
  * nothing a visitor types is stored: per-request memory and budget are reset after every answer, the
    audit trail keeps only sizes, ids and decisions, and the server log line has no text.
Counters (requests, statuses, modes) are kept in memory since the last restart and shown at /api/stats.
"""
from __future__ import annotations

import os
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import telemetry
from .holding import Memory
from .llm import BudgetMeter
from .llm.gemini_provider import ProviderError, QuotaExhausted, SpendingBlocked

MAX_CHARS = 400
PER_MINUTE, PER_DAY = 6, 60
LIVE_DAILY_CAP = int(os.environ.get("DEMO_LIVE_DAILY_CAP", "300"))
STATIC = Path(__file__).with_name("web_static")
OUR_SPANS = {"demo.request", "holding.ask", "retrieval", "retrieval.subagent", "analyst.generate"}
SPAN_ATTRS = ("status", "sub_queries", "hits", "model", "tokens.input", "tokens.output", "guard.ok", "guard.problems",
              "attempt", "sources", "repaired", "citations", "k")

_lock = threading.Lock()
_holdings: dict[str, object] = {}
_exporter = None
_hits: dict[str, deque] = defaultdict(deque)
_day = {"date": time.strftime("%Y-%m-%d"), "live": 0}
STATS: Counter = Counter()
STARTED = time.time()


class Ask(BaseModel):
    question: str = Field(min_length=3, max_length=MAX_CHARS)
    live: bool = True


def _setup_tracing() -> None:
    global _exporter
    if telemetry.enabled() and _exporter is None:
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
        _exporter = InMemorySpanExporter()
        telemetry.setup(exporter=_exporter)


_llms: dict[str, object] = {}


def _holding(live: bool):
    """One Holding, one set of indexes: a live request only swaps the model. Two Holdings would build every
    index twice and do not fit a 512 MB host. Requests are serialised by _lock, so the swap is safe."""
    if live and "live" in _holdings:              # a separate live holding (used by the tests)
        return _holdings["live"]
    if "offline" not in _holdings:
        from .cli import build_holding
        _holdings["offline"] = build_holding()
    h = _holdings["offline"]
    _llms.setdefault("offline", h.llm)
    if live:
        if "live" not in _llms:
            from .cli import make_llm
            os.environ.setdefault("HOLDING_GEMINI_MODEL", "gemini-3.5-flash-lite")
            _llms["live"] = make_llm("gemini")
        h.llm = _llms["live"]
    else:
        h.llm = _llms["offline"]
    return h


def live_available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def _rate_limited(ip: str) -> str | None:
    now = time.time()
    q = _hits[ip]
    while q and now - q[0] > 86400:
        q.popleft()
    if len(q) >= PER_DAY:
        return "daily limit reached for this visitor (60 questions)"
    if sum(1 for t in q if now - t < 60) >= PER_MINUTE:
        return "too many questions this minute; wait a little"
    q.append(now)
    return None


def _live_slot() -> bool:
    today = time.strftime("%Y-%m-%d")
    if _day["date"] != today:
        _day.update(date=today, live=0)
    if _day["live"] >= LIVE_DAILY_CAP:
        return False
    _day["live"] += 1
    return True


def _spans(trace_id: int) -> list[dict]:
    if _exporter is None:
        return []
    spans = [s for s in _exporter.get_finished_spans() if s.context.trace_id == trace_id and s.name in OUR_SPANS]
    _exporter.clear()
    names = {s.context.span_id: s.name for s in spans}
    out = [{"name": s.name, "parent": names.get(s.parent.span_id) if s.parent else None,
            "start_ms": s.start_time / 1e6, "ms": round((s.end_time - s.start_time) / 1e6, 1),
            "attributes": {k: v for k, v in (s.attributes or {}).items() if k in SPAN_ATTRS}} for s in spans]
    t0 = min((x["start_ms"] for x in out), default=0)
    for x in out:
        x["start_ms"] = round(x["start_ms"] - t0, 1)
    return sorted(out, key=lambda x: x["start_ms"])


def _answer(h, question: str) -> tuple[object, list[dict], list[dict]]:
    before = len(h.audit.entries)
    try:
        with telemetry.span("demo.request") as root:
            res = h.ask(question)
        trace_id = root.get_span_context().trace_id if root is not None else 0
        audit = [{"seq": e["seq"], "agent": e["agent"], "event": e["event"], "hash": e["hash"][:12]}
                 for e in h.audit.entries[before:]]
        return res, _spans(trace_id), audit
    finally:
        # nothing a visitor typed stays in the process: fresh memory and budget for the next request
        h.memory = Memory()
        h.budget = BudgetMeter(dict(h.budget.limits))
        if len(h.audit.entries) > 5000:
            del h.audit.entries[:-1000]




@asynccontextmanager
async def _lifespan(_app):
    _setup_tracing()
    _holding(False)                       # build the offline indexes before the first visitor
    if os.environ.get("HOLDING_EMBED_LEAN") == "1":        # the small demo host: load the model now
        from .retrieval.dense import warm_up
        print(f"local embedding model loaded at start-up: {warm_up()}", flush=True)
    yield


app = FastAPI(title="agent-holding demo", docs_url=None, redoc_url=None, lifespan=_lifespan)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/stats")
def stats():
    return {"since": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(STARTED)), "requests": STATS["requests"],
            "by_status": {k[7:]: v for k, v in STATS.items() if k.startswith("status:")},
            "by_mode": {k[5:]: v for k, v in STATS.items() if k.startswith("mode:")},
            "rate_limited": STATS["rate_limited"], "live_available": live_available(),
            "live_today": _day["live"], "live_daily_cap": LIVE_DAILY_CAP}


@app.post("/api/ask")
def ask(body: Ask, request: Request):
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
    with _lock:
        why = _rate_limited(ip)
        if why:
            STATS["rate_limited"] += 1
            raise HTTPException(429, why)
        want_live = body.live and live_available()
        mode, note = "offline", None
        if want_live and _live_slot():
            mode = "live"
        elif want_live:
            note = "the live model's daily cap is reached; this answer comes from the offline model"
        t = time.perf_counter()
        h = _holding(mode == "live")
        try:
            res, spans, audit = _answer(h, body.question)
        except (QuotaExhausted, SpendingBlocked, ProviderError) as e:   # the provider stopped: answer offline
            STATS[f"provider:{type(e).__name__}"] += 1
            note = "the live model is unavailable right now; this answer comes from the offline model"
            mode, h = "offline", _holding(False)
            if _exporter is not None:
                _exporter.clear()
            res, spans, audit = _answer(h, body.question)
        ms = round((time.perf_counter() - t) * 1000)
        STATS["requests"] += 1
        STATS[f"status:{res.status}"] += 1
        STATS[f"mode:{mode}"] += 1
    print(f"ask status={res.status} mode={mode} ms={ms} chars={len(body.question)}", flush=True)
    by_id = h.by_id
    return JSONResponse({
        "status": res.status, "answer": res.answer, "mode": mode, "note": note, "ms": ms,
        "model": "gemini-3.5-flash-lite" if mode == "live" else "offline extractive (no LLM)",
        "citations": [{"id": c, "company": by_id[c].company, "year": by_id[c].fiscal_year,
                       "url": by_id[c].source_url, "text": by_id[c].text[:700]} for c in res.citations if c in by_id],
        "problems": res.problems, "sub_queries": res.sub_queries, "quarantined": res.quarantined,
        "repaired": res.repaired, "skill": res.skill, "spans": spans, "audit": audit,
    })
