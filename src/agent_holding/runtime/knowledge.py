"""Read the private knowledge layer into what the checks need: mechanism ids with their evidence tier, and the
phrases that present a myth as a fact.

The layer is QANATONE's own research and is not in this repository (docs/RUNTIME.md "Sources of truth"). Point
HOLDING_KNOWLEDGE_DIR at a checkout of the private repository. Without it the result is empty, and the checks
that need it fail closed (they report the missing catalogue instead of passing the text).
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

DEFAULT = Path(__file__).resolve().parents[4] / "holding-private" / "knowledge" / "katman"


def knowledge_dir() -> Path:
    return Path(os.environ.get("HOLDING_KNOWLEDGE_DIR", DEFAULT))


def load_knowledge(root: Path | None = None) -> dict:
    root = Path(root) if root is not None else knowledge_dir()
    mech_file = root / "behaviour" / "mechanisms.yaml"
    if not mech_file.is_file():
        return {}
    mech = yaml.safe_load(mech_file.read_text(encoding="utf-8"))["mechanisms"]
    out: dict = {"mechanisms": {mid: m["tier"] for mid, m in mech.items()}}
    myth_file = root / "behaviour" / "myth-phrases.yaml"
    phrases: list[str] = []
    if myth_file.is_file():
        for m in yaml.safe_load(myth_file.read_text(encoding="utf-8"))["myths"].values():
            phrases += [p for p in m.get("match", []) if p not in phrases]
    out["myth_phrases"] = phrases
    return out
