"""Native orchestrator vs the LangGraph wiring on every gold question (offline model).

    python scripts/graph_parity.py --out results/graph_parity.json

Same steps, two drivers: the result must match field by field and the audit trails event by event.
Latency is measured on a warm process, each driver three times per question, interleaved; the reported
overhead is the median per-request difference.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_holding.cli import build_holding  # noqa: E402
from agent_holding.evals.data import qa  # noqa: E402
from agent_holding.graph import ask_graph, build_graph  # noqa: E402

FIELDS = ("status", "answer", "citations", "problems", "repaired", "sub_queries", "quarantined", "skill")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    a = ap.parse_args()
    native, graphed = build_holding(), build_holding()
    graph = build_graph(graphed)
    questions = [q["question"] for q in qa()]
    mismatches, t_native, t_graph = [], [], []
    for q in questions:
        r1, r2 = native.ask(q), ask_graph(graphed, graph, q)
        diff = [f for f in FIELDS if getattr(r1, f) != getattr(r2, f)]
        if diff:
            mismatches.append({"question": q, "fields": diff})
    events_native = [e["event"] for e in native.audit.entries]
    events_graph = [e["event"] for e in graphed.audit.entries]
    for q in questions:                                   # warm process, interleaved runs
        for _ in range(a.repeats):
            t = time.perf_counter(); native.ask(q); t_native.append(time.perf_counter() - t)
            t = time.perf_counter(); ask_graph(graphed, graph, q); t_graph.append(time.perf_counter() - t)
    per_req = [g - n for g, n in zip(t_graph, t_native)]
    out = {
        "questions": len(questions),
        "result_mismatches": mismatches,
        "audit_events_identical": events_native == events_graph,
        "audit_events": len(events_native),
        "median_ms_native": round(statistics.median(t_native) * 1000, 2),
        "median_ms_graph": round(statistics.median(t_graph) * 1000, 2),
        "median_overhead_ms": round(statistics.median(per_req) * 1000, 2),
        "runs_per_driver": len(t_native),
    }
    Path(a.out).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))
    return 0 if not mismatches and out["audit_events_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
