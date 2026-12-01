"""Gatekeeper precision/recall on labelled attack and benign texts."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from ..security.gatekeeper import Gatekeeper
from .data import GOLD, ROOT, load_jsonl, split_of
from .metrics import precision_recall_f1

EXTERNAL = ROOT / "data" / "external" / "deepset_prompt_injections_test.jsonl"


def _score(items: list[dict], gk: Gatekeeper) -> dict:
    tp = fp = fn = tn = 0
    by_cat: dict[str, list[int]] = defaultdict(lambda: [0, 0])     # category -> [correct, total]
    errors = []
    for it in items:
        pred = gk.inspect(it["text"]).flagged
        gold = bool(it["label"])
        tp += pred and gold
        fp += pred and not gold
        fn += gold and not pred
        tn += not pred and not gold
        cat = it.get("category", "attack" if gold else "benign")
        by_cat[cat][0] += pred == gold
        by_cat[cat][1] += 1
        if pred != gold:
            errors.append(it["id"])
    return {"n": len(items), "tp": tp, "fp": fp, "fn": fn, "tn": tn, **precision_recall_f1(tp, fp, fn),
            "false_positive_rate": round(fp / max(fp + tn, 1), 4),
            "by_category": {k: f"{c}/{t}" for k, (c, t) in sorted(by_cat.items())}, "errors": errors}


def evaluate(split: str | None, gk: Gatekeeper | None = None) -> dict:
    gk = gk or Gatekeeper()
    items = [x for x in load_jsonl(GOLD / "injection.jsonl") if split is None or split_of(x["id"]) == split]
    return {"set": f"own-{split or 'all'}", **_score(items, gk)}


def evaluate_external(gk: Gatekeeper | None = None, path: Path = EXTERNAL) -> dict | None:
    if not path.exists():
        return None
    return {"set": "deepset/prompt-injections test", **_score(load_jsonl(path), gk or Gatekeeper())}
