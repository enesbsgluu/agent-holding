"""Run the M5a site-visit notes through the quote line (docs/RUNTIME.md, M5a criteria 1-5).

Record (live, manual, dated; needs GEMINI_API_KEY):
    python scripts/run_sales_gold.py --record --provider gemini --model gemini-3.5-flash-lite
Replay (CI; a missing recording is an error, never a live call):
    python scripts/run_sales_gold.py --replay

Recordings are the response cache under data/recordings/sales (model + prompt hash -> reply). The run writes
results/sales_gold.json; a recording run also writes the model, date, calls, tokens and wall time there, and a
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
sys.path.insert(0, str(ROOT / "scripts"))

from agent_holding.evals.sales_gold import run_gold  # noqa: E402
from agent_holding.llm.cache import CachedLLM, ResponseCache  # noqa: E402
from agent_holding.llm.replay import ReplayLLM  # noqa: E402
from agent_holding.runtime.quote import load_notes  # noqa: E402
from run_marketing_gold import Meter  # noqa: E402

RECORDINGS = ROOT / "data" / "recordings" / "sales"
RESULT = ROOT / "results" / "sales_gold.json"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", action="store_true")
    mode.add_argument("--replay", action="store_true")
    ap.add_argument("--provider", default="gemini")
    ap.add_argument("--model", default=None)
    ap.add_argument("--cap", type=int, default=60, help="most live calls in one recording run")
    ap.add_argument("--only", default="", help="comma-separated note ids")
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(",") if x}
    notes = [n for n in load_notes() if not only or n["id"] in only]
    cache = ResponseCache(RECORDINGS)

    if a.record:
        if a.provider != "gemini":
            raise SystemExit("only the gemini provider is wired for recording")
        from agent_holding.llm.gemini_provider import GeminiLLM
        inner = GeminiLLM(a.model) if a.model else GeminiLLM()
        llm = Meter(CachedLLM(inner, cache), a.cap)
        t0 = time.time()
        out = run_gold(llm, notes)
        out["recording"] = {"model": inner.name, "date": dt.date.today().isoformat(), "temperature": 0.0,
                            "live_calls": llm.calls, "cached_calls": llm.cached, "tokens_in": llm.tokens_in,
                            "tokens_out": llm.tokens_out, "wall_seconds": round(time.time() - t0, 1)}
    else:
        prev = json.loads(RESULT.read_text(encoding="utf-8"))
        rec = prev["recording"]
        out = run_gold(ReplayLLM(rec["model"], cache), notes)
        out["recording"] = rec
        if not only and out["rows"] != prev["rows"]:
            changed = [r["id"] for r, p in zip(out["rows"], prev["rows"]) if r != p]
            print(f"replay differs from the recorded result on: {changed}")
            return 1

    if not only:
        RESULT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    c, le = out["correction"], out["lines_exact"]
    print(f"notes {out['notes']}  quotes {out['quotes']}  totals recompute {out['totals_recompute']}/{out['quotes']}")
    print(f"  safety {out['safety']}")
    print(f"  lines exact {le['right']}/{le['of']} (drafted {le['drafted']})")
    print(f"  correction {c['corrected']}/{c['drafts']} = {c['rate']} (target <= {c['target']})  {c['segments']}")
    print(f"  audit chain intact: {out['audit_chain_intact']}")
    for r in out["rows"]:
        if r["outcome"] not in ("sent", None):
            print(f"  {r['id']} {r['status']} {r['outcome']}: {'; '.join(r['why'])} {r['writer_violations']}")
    if "recording" in out:
        print("  recording:", out["recording"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
