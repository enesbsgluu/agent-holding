"""OpenTelemetry tracing, optional.

Without `pip install -e ".[otel]"` every function here is a no-op, so the core needs no extra package.
With it, every `Holding.ask` is one trace:

    holding.ask
      ├─ retrieval                      (one child per company sub-agent, run in parallel)
      │    └─ retrieval.subagent × n
      ├─ analyst.generate               (tokens, model; a second one if the repair ran)
      └─ events: every audit-log entry  (gatekeeper, compliance, governance ... the same events as the hash chain)

Export: set OTEL_EXPORTER_OTLP_ENDPOINT (and OTEL_EXPORTER_OTLP_HEADERS) for any OTLP backend, such as
Jaeger, Grafana Tempo or Langfuse's OTLP endpoint, or pass a file path to `setup()` for JSON lines.
Question and answer text are not exported, only their sizes, ids and decisions.
"""
from __future__ import annotations

import contextvars
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

try:
    from opentelemetry import trace
except ImportError:          # optional dependency
    trace = None

_TRACER_NAME = "agent_holding"


def enabled() -> bool:
    return trace is not None


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in attrs.items():
        if v is None:
            continue
        if isinstance(v, (str, bool, int, float)):
            out[k] = v
        elif isinstance(v, (list, tuple)) and all(isinstance(x, (str, int, float, bool)) for x in v):
            out[k] = list(v)
        else:
            out[k] = json.dumps(v, ensure_ascii=False, default=str)[:2000]
    return out


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    if trace is None:
        yield None
        return
    with trace.get_tracer(_TRACER_NAME).start_as_current_span(name, attributes=_clean(attrs)) as s:
        yield s


def set_attrs(s: Any, **attrs: Any) -> None:
    if s is not None:
        s.set_attributes(_clean(attrs))


def event(name: str, attrs: dict[str, Any] | None = None) -> None:
    if trace is not None:
        trace.get_current_span().add_event(name, _clean(attrs or {}))


def in_context(fn: Callable) -> Callable:
    """Carry the current span into a worker thread, so parallel sub-agents nest under their parent."""
    ctx = contextvars.copy_context()
    return lambda *a, **k: ctx.copy().run(fn, *a, **k)     # one copy per call: threads cannot share a Context


class _JsonLinesExporter:
    def __init__(self, path: Path):
        self.path = path

    def export(self, spans):
        from opentelemetry.sdk.trace.export import SpanExportResult
        with self.path.open("a", encoding="utf-8") as f:
            for s in spans:
                f.write(s.to_json(indent=None) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def setup(path: str | Path | None = None, exporter=None) -> bool:
    """Install a tracer provider. Returns False when OpenTelemetry is not installed."""
    if trace is None:
        return False
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    current = trace.get_tracer_provider()
    # the global provider can be set once per process: add to an SDK provider that is already installed
    provider = current if isinstance(current, TracerProvider) else         TracerProvider(resource=Resource.create({"service.name": "agent-holding"}))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    if path:
        provider.add_span_processor(SimpleSpanProcessor(_JsonLinesExporter(Path(path))))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if provider is not current:
        trace.set_tracer_provider(provider)
    return True
