"""Headless CLI.

  holding ask "Why did Hershey's net sales grow in 2010?" [--live] [--samples 3]
  holding eval [--gate]          run every evaluation, write results/, check regression floors
  holding redteam                gatekeeper on the attack sets (own + deepset)
  holding tools verify           show which tools are enabled and why
  holding audit verify <file>    verify a hash-chained audit log
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def make_llm(provider: str, model: str | None = None):
    """A live provider behind the response cache. Claude needs the `live` extra; Gemini uses only the
    standard library and reads GEMINI_API_KEY from the environment."""
    from .llm.cache import CachedLLM, ResponseCache
    if provider == "gemini":
        from .llm.gemini_provider import GeminiLLM
        inner = GeminiLLM(model) if model else GeminiLLM()
    elif provider == "claude":
        from .llm.anthropic_provider import ClaudeLLM
        inner = ClaudeLLM(model) if model else ClaudeLLM()
    else:
        raise ValueError(f"unknown provider {provider!r}")
    return CachedLLM(inner, ResponseCache(ROOT / ".cache" / "llm"))


def _llm(live: bool, provider: str = "claude"):
    return make_llm(provider) if live else None


def _retrieval_config():
    from .ingest import ChunkConfig
    from .retrieval import RetrievalConfig
    p = ROOT / "config" / "retrieval.json"
    if not p.exists():
        return ChunkConfig(), RetrievalConfig()
    s = json.loads(p.read_text(encoding="utf-8"))
    return ChunkConfig(max_chars=s.pop("chunk_chars")), RetrievalConfig(**s)


def build_holding(live: bool = False, audit: Path | None = None, provider: str = "claude", llm=None):
    from .ingest import load_chunks
    from .orchestrator import Holding
    cc, rc = _retrieval_config()
    return Holding(chunks=load_chunks(cc), llm=llm or _llm(live, provider), retrieval=rc, audit_path=audit)


def cmd_ask(a) -> int:
    if a.trace or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from . import telemetry
        if not telemetry.setup(a.trace):
            print('tracing needs: pip install -e ".[otel]"', file=sys.stderr)
    h = build_holding(a.live, Path(a.audit) if a.audit else None, provider=a.provider)
    r = h.ask(a.question, samples=a.samples)
    print(json.dumps({"status": r.status, "answer": r.answer, "citations": r.citations, "skill": r.skill,
                      "sub_queries": r.sub_queries, "quarantined": r.quarantined, "problems": r.problems,
                      "repaired": r.repaired}, indent=1, ensure_ascii=False))
    if a.publish and r.status == "answered":
        block, decision, problems = h.publish_block(r)
        print(json.dumps({"answer_block": block, "decision": getattr(decision, "status", None), "problems": problems}, indent=1))
    return 0 if r.status in ("answered", "insufficient") else 2


def cmd_eval(a) -> int:
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_evals
    return run_evals.main(gate=a.gate)


def cmd_redteam(a) -> int:
    from .evals.guard_eval import evaluate, evaluate_all
    out = [evaluate("dev"), *evaluate_all()]
    for r in filter(None, out):
        r.pop("errors", None)
        r.pop("by_category", None)
        print(json.dumps(r, ensure_ascii=False))
    return 0


def cmd_verify_config(a) -> int:
    from .holding.config_check import verify
    problems = verify()
    if problems:
        for p in problems:
            print("CONFIG PROBLEM:", p)
        return 1
    print("config integrity: authority cards, skills, tools and thresholds all agree")
    return 0


def cmd_tools(a) -> int:
    from .security import ToolRegistry
    reg = ToolRegistry.from_files(ROOT / "config" / "tools.yaml", ROOT / "config" / "tools.lock.json")
    for st in reg.status.values():
        print(f"{st.name:<20} {'enabled' if st.enabled else 'DISABLED':<9} {st.reason} {','.join(st.rules)}")
    return 0 if all(s.enabled for s in reg.status.values()) else 1


def cmd_gate(a) -> int:
    """Ask an authority file what would happen to one action. Nothing real runs: the action is a no-op."""
    from .holding import AuditLog, AuthorityGate
    g = AuthorityGate.from_yaml(Path(a.cards), AuditLog(), first_month_mode=a.first_month)
    d = g.request(a.agent, a.action, {}, lambda p: "no-op")
    print(json.dumps({"agent": a.agent, "action": a.action, "status": d.status, "level": d.level, "reason": d.reason}))
    return 0


def cmd_audit(a) -> int:
    from .holding import AuditLog
    ok, seq = AuditLog(Path(a.file)).verify()
    print("audit chain intact" if ok else f"audit chain BROKEN at entry {seq}")
    return 0 if ok else 1


def cmd_coverage(a) -> int:
    """How each card's never items are enforced (docs/RUNTIME.md acceptance criterion 5): by code, partly by
    code, by a planned check, or left to review. Reported, not a target."""
    from .runtime import load_runtime
    rt = load_runtime()
    c = rt.coverage()
    print(f"runtime.yaml from qanatone-agents {rt.commit[:12]}, {len(rt.cards)} cards")
    print(f"{c['items']} never items: {c['code']} by code, {c['code_and_review']} partly by code and partly by review, "
          f"{c['planned_check']} waiting for a planned check, {c['review']} left to review")
    for cid, card in sorted(rt.cards.items()):
        n = len(card.never)
        by_code = sum(1 for i in card.never if i.enforced_by_code)
        print(f"  {cid:<22} {by_code}/{n} by code; checks: {', '.join(x.id for x in card.checks()) or '-'}")
    if a.review:
        print("left to review:")
        seen = set()
        for card in rt.cards.values():
            for i in card.never:
                if not i.enforced_by_code and i.text not in seen:
                    seen.add(i.text)
                    print(f"  - {i.text}: {i.review or 'planned check ' + ', '.join(i.checks)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="holding")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ask")
    p.add_argument("question")
    p.add_argument("--live", action="store_true", help="use a live model instead of the offline extractive model")
    p.add_argument("--provider", choices=["claude", "gemini"], default="claude", help="live provider (default: claude)")
    p.add_argument("--samples", type=int, default=1, help="self-consistency samples (test-time compute)")
    p.add_argument("--publish", action="store_true", help="draft a GEO/AEO answer block (publishing is level C)")
    p.add_argument("--audit", help="append the audit trail to this JSONL file")
    p.add_argument("--trace", help="write OpenTelemetry spans to this JSONL file (OTLP export uses OTEL_EXPORTER_OTLP_ENDPOINT)")
    p.set_defaults(fn=cmd_ask)
    p = sub.add_parser("eval")
    p.add_argument("--gate", action="store_true", help="exit non-zero if a metric falls below its floor")
    p.set_defaults(fn=cmd_eval)
    sub.add_parser("redteam").set_defaults(fn=cmd_redteam)
    sub.add_parser("verify-config").set_defaults(fn=cmd_verify_config)
    p = sub.add_parser("gate", help="what the approval gate does with one action on an authority file")
    p.add_argument("agent")
    p.add_argument("action")
    p.add_argument("--cards", default=str(ROOT / "config" / "holding.yaml"),
                   help="authority file, e.g. tests/data/qanatone_authority.yaml from qanatone-agents")
    p.add_argument("--first-month", action="store_true", help="first-month mode: every action needs a person")
    p.set_defaults(fn=cmd_gate)
    p = sub.add_parser("tools")
    p.add_argument("action", choices=["verify"])
    p.set_defaults(fn=cmd_tools)
    p = sub.add_parser("coverage", help="how the cards' never items are enforced (by code or by review)")
    p.add_argument("--review", action="store_true", help="also list the items left to review, with reasons")
    p.set_defaults(fn=cmd_coverage)
    p = sub.add_parser("audit")
    p.add_argument("action", choices=["verify"])
    p.add_argument("file")
    p.set_defaults(fn=cmd_audit)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
