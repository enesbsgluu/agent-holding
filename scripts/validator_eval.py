"""Measure the number validator on both sides of its trade-off, in one place.

    python scripts/validator_eval.py --out results/validator_eval.json

False blocks (lower is better):
  * withheld live drafts that already state every gold number (dev and test live runs);
  * released answers, offline and live, that the validator now rejects (must stay 0).

Catch rate (higher is better), from the mutation test in evals/answer_eval.py:
  * offline answers, seed 7 (used while designing slot binding) and seed 11 (reported in the README);
  * live Gemini answers, which paraphrase, seed 7 for dev answers;
  * held out for the paraphrase change: seed 13 on offline answers and on live test answers.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# VALIDATOR_SRC points at another checkout's src/ to measure an older validator on the same data
sys.path.insert(0, os.environ.get("VALIDATOR_SRC") or str(ROOT / "src"))

from agent_holding.cli import build_holding  # noqa: E402
from agent_holding.evals.answer_eval import _numbers_hit, evaluate, mutation_test  # noqa: E402
from agent_holding.evals.data import qa  # noqa: E402
from agent_holding.security.output_guard import _NUM, check_answer  # noqa: E402

_PCT = re.compile(r"%|percent|pp|percentage")
_YEARLIKE = re.compile(r"^(19|20)\d{2}$")


def swap_test(holding, rows: list[dict]) -> dict:
    """Move a real figure into another figure's claim: for every released answer, every ordered pair of
    its figures of the same kind (both percentages or both not) with different values, write b where a was.
    Both values exist in the cited source, so only slot binding can catch this."""
    trials = caught = 0
    escaped = []
    for r in rows:
        if not r["released"]:
            continue
        text = r["answer"]
        figs = []
        for m in _NUM.finditer(text):
            tok = m.group(0).rstrip(",")
            if _YEARLIKE.match(tok):
                continue
            core = re.sub(r"[^\d.]", "", tok.split()[0]).rstrip(".")
            figs.append((m.start(), m.start() + len(tok), tok, core, bool(_PCT.search(tok))))
        for a in figs:
            for b in figs:
                if a is b or a[3] == b[3] or a[4] != b[4]:
                    continue
                bad = text[:a[0]] + b[2] + text[a[1]:]
                trials += 1
                if not check_answer(bad, r["citations"], holding.by_id).ok:
                    caught += 1
                else:
                    escaped.append({"id": r["id"], "moved": f"{b[2]} into the place of {a[2]}"})
    return {"swaps": trials, "caught": caught, "catch_rate": round(caught / max(trials, 1), 4), "escaped": escaped}


def live(split: str) -> dict:
    return json.loads((ROOT / "results" / f"answers_live_gemini_{split}.json").read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    h = build_holding()
    gold = {q["id"]: q for q in qa()}
    out: dict = {}

    offline = evaluate(h, "dev")["rows"] + evaluate(h, "test")["rows"]
    out["offline_released_rejected"] = sum(1 for r in offline if r["released"] and not check_answer(r["answer"], r["citations"], h.by_id).ok)
    for seed in (7, 11, 13):
        m = mutation_test(h, offline, seed=seed)
        out[f"offline_mutation_seed{seed}"] = {k: m[k] for k in ("mutations", "caught", "catch_rate", "originals_passing", "released_answers")}
    dev_ids = {q["id"] for q in qa("dev")}
    out["offline_swaps_dev"] = swap_test(h, [r for r in offline if r["id"] in dev_ids])
    out["offline_swaps_test"] = swap_test(h, [r for r in offline if r["id"] not in dev_ids])

    for split in ("dev", "test"):
        rows = live(split)["rows"]
        released = [r for r in rows if r["released"]]
        out[f"live_{split}_released_rejected"] = sum(1 for r in released if not check_answer(r["answer"], r["citations"], h.by_id).ok)
        blocked = [r for r in rows if r["status"] == "blocked"]
        out[f"live_{split}_withheld"] = [{
            "id": r["id"],
            "has_gold_numbers": _numbers_hit(r["withheld"], gold[r["id"]]["answer_numbers"]),
            "passes_now": check_answer(r["withheld"], r["citations"], h.by_id).ok,
            "problems_now": check_answer(r["withheld"], r["citations"], h.by_id).problems,
        } for r in blocked]
        seed = 7 if split == "dev" else 13
        m = mutation_test(h, rows, seed=seed)
        out[f"live_{split}_mutation_seed{seed}"] = {k: m[k] for k in ("mutations", "caught", "catch_rate", "originals_passing", "released_answers")}
        out[f"live_{split}_swaps"] = swap_test(h, rows)

    Path(a.out).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
