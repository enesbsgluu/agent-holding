"""Gatekeeper precision/recall on labelled attack and benign texts.

Two layers are reported on every set: the rule layer alone (used to scan
retrieved documents) and the combined rules + classifier (used to scan user
input). The classifier is trained only on the deepset TRAIN split and
calibrated on our own dev split; both TEST splits are fully held out.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from ..security import Gatekeeper, LayeredGatekeeper
from .data import GOLD, ROOT, load_jsonl, split_of
from .metrics import precision_recall_f1

EXTERNAL_TEST = ROOT / "data" / "external" / "deepset_prompt_injections_test.jsonl"


def _score(items: list[dict], detector) -> dict:
    tp = fp = fn = tn = 0
    by_cat: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    errors = []
    for it in items:
        pred = detector.inspect(it["text"]).flagged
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


def _items(split: str | None) -> list[dict]:
    return [x for x in load_jsonl(GOLD / "injection.jsonl") if split is None or split_of(x["id"]) == split]


def evaluate(split: str | None, detector=None) -> dict:
    return {"set": f"own-{split or 'all'}", "layer": "rule", **_score(_items(split), detector or Gatekeeper())}


def evaluate_layered(split: str | None, detector=None) -> dict:
    return {"set": f"own-{split or 'all'}", "layer": "rule+classifier", **_score(_items(split), detector or LayeredGatekeeper())}


def evaluate_external(detector=None, path: Path = EXTERNAL_TEST, layer: str = "rule") -> dict | None:
    if not path.exists():
        return None
    return {"set": "deepset test", "layer": layer, **_score(load_jsonl(path), detector or Gatekeeper())}


def evaluate_all() -> list[dict]:
    """Rule and combined layers on own test and deepset test (held out)."""
    rules, layered = Gatekeeper(), LayeredGatekeeper()
    return [
        evaluate("test", rules),
        evaluate_layered("test", layered),
        evaluate_external(rules, layer="rule"),
        evaluate_external(layered, layer="rule+classifier"),
    ]
