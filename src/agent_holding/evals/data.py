"""Gold sets and the frozen dev/test split.

The split is a deterministic function of the item id (SHA-256), so it never
changes when items are added or reordered. Tuning (sweeps, rule edits) may only
read the dev split; the test split is reported, never optimised against.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GOLD = ROOT / "data" / "gold"


def split_of(item_id: str) -> str:
    return "test" if int(hashlib.sha256(item_id.encode()).hexdigest(), 16) % 2 else "dev"


def load_jsonl(path: Path) -> list[dict]:
    # split on "\n" only: str.splitlines() would also break on U+2028 inside a JSON string
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").split("\n") if ln.strip()]


def qa(split: str | None = None) -> list[dict]:
    items = load_jsonl(GOLD / "qa.jsonl")
    return [q for q in items if split is None or split_of(q["id"]) == split]


def ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def relevant_ids(item: dict, chunks) -> set[str]:
    """A chunk is relevant when it contains the item's evidence span (whitespace-normalised)."""
    ev = ws(item["evidence"])
    return {c.chunk_id for c in chunks if c.doc_id == item["doc_id"] and ev in ws(c.text)}
