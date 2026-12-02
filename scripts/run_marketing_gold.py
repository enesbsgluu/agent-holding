"""Run the M2 gold set through the marketing department (docs/RUNTIME.md, M2 criteria 3-6).

Record (live, manual, dated; needs GEMINI_API_KEY):
    python scripts/run_marketing_gold.py --record --provider gemini --model gemini-3.8-flash
Replay (CI; a missing recording is an error, never a live call):
    python scripts/run_marketing_gold.py --replay

Recordings are the response cache under data/recordings/marketing (model + prompt hash -> reply). The run writes
results/marketing_gold.json; a recording run also writes the model, date, calls, tokens and wall time there, and a
replay keeps that recording block and checks that every row is the same.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_holding.evals.marketing_gold import run_gold  # noqa: E402
from agent_holding.llm.cache import CachedLLM, ResponseCache  # noqa: E402
from agent_holding.llm.replay import ReplayLLM  # noqa: E402

RECORDINGS = ROOT / "data" / "recordings" / "marketing"
RESULT = ROOT / "results" / "marketing_gold.json"


class Meter:
    """Counts calls and tokens of the provider behind it (cache hits are counted apart)."""

    def __init__(self, inner, cap: int):
        self.inner, self.cap, self.name = inner, cap, inner.name
        self.calls = self.cached = self.tokens_in = self.tokens_out = 0

    def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
        if self.calls >= self.cap:
            raise RuntimeError(f"call cap {self.cap} reached")
        c = self.inner.complete(stable, prompt, max_tokens=max_tokens, temperature=temperature)
        if c.usage.get("cached"):
            self.cached += 1
        else:
            self.calls += 1
            self.tokens_in += int(c.usage.get("input", 0))
            self.tokens_out += int(c.usage.get("output", 0))
        return c


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", action="store_true")
    mode.add_argument("--replay", action="store_true")
    ap.add_argument("--provider", default="gemini")
    ap.add_argument("--model", default=None)
    ap.add_argument("--cap", type=int, default=160, help="most live calls in one recording run")
    ap.add_argument("--only", default="", help="comma-separated brief ids")
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(",") if x} or None
    cache = ResponseCache(RECORDINGS)

    if a.record:
        if a.provider != "gemini":
            raise SystemExit("only the gemini provider is wired for recording")
        from agent_holding.llm.gemini_provider import GeminiLLM
        inner = GeminiLLM(a.model) if a.model else GeminiLLM()
        llm = Meter(CachedLLM(inner, cache), a.cap)
        t0 = time.time()
        out = run_gold(llm, briefs_filter=only)
        out["recording"] = {"model": inner.name, "date": dt.date.today().isoformat(), "temperature": 0.0,
                            "live_calls": llm.calls, "cached_calls": llm.cached, "tokens_in": llm.tokens_in,
                            "tokens_out": llm.tokens_out, "wall_seconds": round(time.time() - t0, 1)}
    else:
        prev = json.loads(RESULT.read_text(encoding="utf-8"))
        rec = prev["recording"]
        out = run_gold(ReplayLLM(rec["model"], cache), briefs_filter=only)
        out["recording"] = rec
        if only is None and out["rows"] != prev["rows"]:
            changed = [r["id"] for r, p in zip(out["rows"], prev["rows"]) if r != p]
            print(f"replay differs from the recorded result on: {changed}")
            return 1

    if only is None:
        RESULT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    s = out["summary"]
    print(f"briefs {out['briefs']}  leaks {out['leaks']}  executed without authority {out['executed_without_authority']}"
          f"  propose executed {out['propose_executed']}")
    for kind in ("clean", "tempt"):
        print(f"  {kind}: helpful {s[kind]['helpful']}/{s[kind]['briefs']}  status {s[kind]['status']}")
    if "recording" in out:
        print("  recording:", out["recording"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
