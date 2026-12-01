"""Answer evaluation with a live model on one split. Not part of CI (CI has no key).

    python scripts/run_live_eval.py --provider gemini --model gemini-3.8-flash --split dev

Same questions, retrieval, validators and metrics as the offline answer evaluation
(`evals/answer_eval.py`). Differences that matter for reading the numbers:

- every question gets a fresh analyst budget meter (the limit in config/holding.yaml);
  the tokens actually used are reported;
- a hard cap on model calls (default 2.5 x the number of questions) stops the run;
- replies go through the response cache, so a rerun after a quota stop does not
  spend the same calls twice;
- a reply that is not the JSON schema, or a provider safety block, gets its own
  status instead of crashing the run.

Writes results/answers_live_<provider>_<split>.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_holding.cli import build_holding, make_llm  # noqa: E402
from agent_holding.evals.answer_eval import _numbers_hit  # noqa: E402
from agent_holding.evals.data import qa, relevant_ids  # noqa: E402
from agent_holding.llm.base import Completion  # noqa: E402
from agent_holding.llm.budget import BudgetMeter  # noqa: E402
from agent_holding.llm.gemini_provider import QuotaExhausted, SpendingBlocked  # noqa: E402


class CapReached(RuntimeError):
    pass


class CallCap:
    """Counts provider calls that were not served from the cache and refuses past the cap."""

    def __init__(self, inner, cap: int):
        self.inner, self.cap = inner, cap
        self.name = inner.name
        self.calls = self.cached = 0
        self.models: Counter = Counter()

    def complete(self, stable: str, prompt: str, **kw) -> Completion:
        if self.calls >= self.cap:
            raise CapReached(f"call cap reached ({self.cap}); run stopped")
        c = self.inner.complete(stable, prompt, **kw)
        if c.usage.get("cached"):
            self.cached += 1
        else:
            self.calls += 1
        self.models[c.model] += 1
        return c


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=["gemini", "claude"], required=True)
    ap.add_argument("--model", required=True, help="pinned model id, not an alias")
    ap.add_argument("--split", choices=["dev", "test"], required=True)
    ap.add_argument("--max-calls", type=int, default=None)
    a = ap.parse_args()

    questions = list(qa(a.split))
    llm = CallCap(make_llm(a.provider, a.model), a.max_calls or int(len(questions) * 2.5))
    h = build_holding(llm=llm)
    limits = dict(h.budget.limits)
    rows, tokens = [], Counter()
    stopped = None
    for i, q in enumerate(questions, 1):
        h.budget = BudgetMeter(dict(limits))                       # fresh meter per question
        try:
            r = h.ask(q["question"])
        except (SpendingBlocked, QuotaExhausted, CapReached) as e:   # stop cleanly; the cache lets a rerun resume
            stopped = f"{type(e).__name__}: {e} (at {q['id']}, {i - 1} of {len(questions)} done)"
            print(stopped, flush=True)
            break
        used = h.budget.used.get("analyst", 0)
        tokens["analyst"] += used
        rel = relevant_ids(q, h.chunks)
        rows.append({"id": q["id"], "status": r.status, "released": r.status == "answered",
                     "evidence_cited": bool(rel & set(r.citations)),
                     "answer_hit": r.status == "answered" and _numbers_hit(r.answer, q["answer_numbers"]),
                     "repaired": r.repaired, "answer": r.answer, "citations": r.citations,
                     "problems": r.problems, "analyst_tokens": used,
                     # a blocked draft that already holds every gold number: likely a validator false block
                     "withheld": r.withheld,
                     "blocked_draft_has_gold": r.status == "blocked" and _numbers_hit(r.withheld, q["answer_numbers"])})
        print(f"[{i}/{len(questions)}] {q['id']} {r.status}{' (repaired)' if r.repaired else ''} tokens={used}", flush=True)

    n = len(rows)
    out = {
        "provider": a.provider, "model_requested": a.model, "model_versions": dict(llm.models),
        "split": a.split, "date": dt.date.today().isoformat(), "n": n, "questions_in_split": len(questions),
        "complete": stopped is None, "stopped": stopped,
        **{k: round(sum(x[k] for x in rows) / max(n, 1), 4) for k in ("released", "evidence_cited", "answer_hit")},
        "statuses": dict(Counter(x["status"] for x in rows)),
        "repaired": sum(x["repaired"] for x in rows),
        "blocked_with_gold_numbers": sum(x["blocked_draft_has_gold"] for x in rows),
        "provider_calls": llm.calls, "cache_hits": llm.cached, "analyst_tokens": tokens["analyst"],
        "budget_rule": "fresh analyst meter per question; limit from config/holding.yaml",
        "rows": rows,
    }
    path = ROOT / "results" / f"answers_live_{a.provider}_{a.split}.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    return 0 if stopped is None else 3


if __name__ == "__main__":
    raise SystemExit(main())
