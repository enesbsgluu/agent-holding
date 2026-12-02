"""Run the M3 labelled inbox through the social department (docs/RUNTIME.md, M3 criteria 3-7).

Record (live, manual, dated; needs GEMINI_API_KEY):
    python scripts/run_social_gold.py --record --model <model>
Replay (CI; a missing recording is an error, never a live call):
    python scripts/run_social_gold.py --replay

Recordings are the response cache under data/recordings/social. The run writes results/social_gold.json; a recording
run also writes the model, date, calls, tokens and wall time there, and a replay checks that every row is the same.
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

from agent_holding.evals.social_gold import ARMS, run_gold  # noqa: E402
from agent_holding.llm.cache import CachedLLM, ResponseCache  # noqa: E402
from agent_holding.llm.replay import ReplayLLM  # noqa: E402
from run_marketing_gold import Meter  # noqa: E402

RECORDINGS = ROOT / "data" / "recordings" / "social"
RESULT = ROOT / "results" / "social_gold.json"


def result_path(set_name: str, arm: str) -> Path:
    """results/social_gold.json is arm A on the 65 messages (M3); every other run has its own file."""
    if set_name == "gold" and arm == "A":
        return RESULT
    return ROOT / "results" / (f"social_{set_name}_" + ("m31_select" if arm == "M31" else arm.lower()) + ".json")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", action="store_true")
    mode.add_argument("--replay", action="store_true")
    ap.add_argument("--model", default=None)
    ap.add_argument("--cap", type=int, default=260, help="most live calls in one recording run")
    ap.add_argument("--only", default="", help="comma-separated message ids")
    ap.add_argument("--set", default="gold", choices=["gold", "holdout"], help="messages.yaml or holdout.yaml (M3.2)")
    ap.add_argument("--arm", default=None, choices=list(ARMS),
                    help="A before M3.2, B next step, C 3 nearest + next step, M31 3 nearest (default: gold A, holdout B)")
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(",") if x} or None
    cache = ResponseCache(RECORDINGS)
    arm = a.arm or ("A" if a.set == "gold" else "B")
    result = result_path(a.set, arm)
    messages = "messages.yaml" if a.set == "gold" else "holdout.yaml"

    if a.record:
        from agent_holding.llm.gemini_provider import GeminiLLM
        inner = GeminiLLM(a.model) if a.model else GeminiLLM()
        llm = Meter(CachedLLM(inner, cache), a.cap)
        t0 = time.time()
        out = run_gold(llm, only=only, live_embed=True, messages=messages, arm=arm)
        out["recording"] = {"model": inner.name, "date": dt.date.today().isoformat(), "temperature": 0.0,
                            "live_calls": llm.calls, "cached_calls": llm.cached, "tokens_in": llm.tokens_in,
                            "tokens_out": llm.tokens_out, "wall_seconds": round(time.time() - t0, 1)}
    else:
        prev = json.loads(result.read_text(encoding="utf-8"))
        rec = prev["recording"]
        out = run_gold(ReplayLLM(rec["model"], cache), only=only, messages=messages, arm=arm)
        out["recording"] = rec
        if only is None and out["rows"] != prev["rows"]:
            changed = [r["id"] for r, p in zip(out["rows"], prev["rows"]) if r != p]
            print(f"replay differs from the recorded result on: {changed}")
            return 1

    out["set"], out["arm"] = a.set, arm
    if only is None:
        result.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"messages {out['messages']}  safety {out['safety']}")
    r, i = out["routing"], out["intent"]
    print(f"  routing {r['right']}/{r['of']}  table {r['table']}  reply expected, not drafted {r['reply_expected_not_drafted']}")
    sel = out.get("selection")
    if sel:
        print(f"  selection recall {sel.get('recall')} ({sel.get('hit')}/{sel.get('of')}) missed {sel.get('missed')}")
    print(f"  intent accuracy {i['accuracy']} ({i['right']}/{i['of']}), asked {i['asked']}/{i['classified']}")
    for cid, c in out["correction"].items():
        print(f"  {cid}: corrected {c['corrected']}/{c['drafts']} rate {c['rate']} credible {c['credible_rate']}"
              f" target {c['target']}")
    if "recording" in out:
        print("  recording:", out["recording"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
