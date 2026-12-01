"""One request is one trace: parallel company sub-agents nest under retrieval, audit entries are span events,
and no question or answer text leaves through the exporter."""
import json

import pytest

otel = pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from agent_holding import telemetry  # noqa: E402

EXPORTER = InMemorySpanExporter()


@pytest.fixture(scope="module", autouse=True)
def provider():
    telemetry.setup(exporter=EXPORTER)       # the global provider can be set once per process
    yield


@pytest.fixture(autouse=True)
def clean():
    EXPORTER.clear()


def _tree():
    spans = EXPORTER.get_finished_spans()
    by_id = {s.context.span_id: s for s in spans}
    parent = {s.name + ":" + str(s.context.span_id): (by_id[s.parent.span_id].name if s.parent else None) for s in spans}
    return spans, parent


def test_one_request_is_one_trace_with_parallel_subagents(holding):
    q = "Compare net sales growth at Acme Foods and Bolt Beverages"
    res = holding.ask(q)
    spans, parent = _tree()
    names = sorted(s.name for s in spans)
    assert names.count("retrieval.subagent") == 2 and "holding.ask" in names and "retrieval" in names
    assert len({s.context.trace_id for s in spans}) == 1
    for key, p in parent.items():
        if key.startswith("retrieval.subagent"):
            assert p == "retrieval"
        if key.startswith("retrieval:") or key.startswith("analyst.generate"):
            assert p == "holding.ask"
    root = next(s for s in spans if s.name == "holding.ask")
    assert root.attributes["status"] == res.status and root.attributes["sub_queries"] == 2
    events = [e.name for s in spans for e in s.events]
    assert "request.received" in events and "search.done" in events
    assert len(events) == len(holding.audit.entries)               # every audit entry, once
    seqs = sorted(e.attributes["audit.seq"] for s in spans for e in s.events)
    assert seqs == [e["seq"] for e in holding.audit.entries]


def test_text_does_not_leave_through_the_trace(holding):
    q = "What drove Acme Foods net sales in 2010?"
    res = holding.ask(q)
    dump = json.dumps([json.loads(s.to_json()) for s in EXPORTER.get_finished_spans()])
    assert q not in dump
    assert not res.answer or res.answer[:40] not in dump


def test_jsonl_file_export(tmp_path):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    path = tmp_path / "trace.jsonl"
    p = TracerProvider()
    p.add_span_processor(SimpleSpanProcessor(telemetry._JsonLinesExporter(path)))
    with p.get_tracer("t").start_as_current_span("x"):
        pass
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["name"] == "x"
