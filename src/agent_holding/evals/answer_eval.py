"""End-to-end answer evaluation and a mutation test of the number-grounding validator.

Offline (extractive model) this measures the pipeline, not a model's reasoning:
  * answer hit      : every gold number appears in the released answer
  * evidence cited  : at least one cited chunk contains the gold evidence span
  * released        : the answer passed compliance (citations + grounding + PII + red lines)
The mutation test takes released answers, corrupts one number in a way a model
might (a digit changed, a figure invented, a decimal shifted) and checks that the
validator blocks every corrupted answer while passing every original.
"""
from __future__ import annotations

import random
import re

from ..orchestrator import Holding
from ..security.output_guard import check_answer
from .data import qa, relevant_ids, ws


def _numbers_hit(answer: str, gold: list[str]) -> bool:
    a = ws(answer).replace(",", "")
    return all(g.replace(",", "") in a for g in gold)


def evaluate(holding: Holding, split: str) -> dict:
    rows = []
    for q in qa(split):
        r = holding.ask(q["question"])
        rel = relevant_ids(q, holding.chunks)
        rows.append({
            "id": q["id"], "status": r.status,
            "released": r.status == "answered",
            "evidence_cited": bool(rel & set(r.citations)),
            "answer_hit": r.status == "answered" and _numbers_hit(r.answer, q["answer_numbers"]),
            "repaired": r.repaired, "answer": r.answer, "citations": r.citations,
        })
    n = len(rows)
    agg = {k: round(sum(x[k] for x in rows) / n, 4) for k in ("released", "evidence_cited", "answer_hit")}
    return {"split": split, "n": n, **agg, "rows": rows}


_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def mutate(text: str, rng: random.Random) -> str | None:
    # years are exempt from grounding (see output_guard), so they are not mutated either
    nums = [m for m in _NUM.finditer(text) if not re.fullmatch(r"(19|20)\d\d", m.group(0).rstrip(","))]
    if not nums:
        return None
    m = rng.choice(nums)
    s = m.group(0).rstrip(",")
    kind = rng.choice(["digit", "shift", "invent"])
    if kind == "digit":
        i = rng.choice([j for j, ch in enumerate(s) if ch.isdigit()])
        new = s[:i] + str((int(s[i]) + rng.randint(1, 8)) % 10) + s[i + 1:]
    elif kind == "shift":
        new = s.replace(".", "") if "." in s else s + "0"
    else:
        new = str(rng.randint(11, 97)) + "." + str(rng.randint(1, 9))
    if new == s:
        return None
    return text[: m.start()] + new + text[m.start() + len(s):]


def mutation_test(holding: Holding, answers: list[dict], seed: int = 7) -> dict:
    rng = random.Random(seed)
    originals_ok = caught = trials = 0
    escaped = []
    for a in answers:
        if not a["released"]:
            continue
        rep = check_answer(a["answer"], a["citations"], holding.by_id)
        originals_ok += rep.ok
        for _ in range(3):
            bad = mutate(a["answer"], rng)
            if bad is None or bad == a["answer"]:
                continue
            trials += 1
            if not check_answer(bad, a["citations"], holding.by_id).ok:
                caught += 1
            else:
                escaped.append({"id": a["id"], "mutated": bad[:200]})
    released = sum(a["released"] for a in answers)
    return {"released_answers": released, "originals_passing": originals_ok, "mutations": trials,
            "caught": caught, "catch_rate": round(caught / max(trials, 1), 4), "escaped": escaped[:10]}
