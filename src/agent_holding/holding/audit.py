"""Tamper-evident audit trail.

Every entry records what an agent saw, did and relied on, and carries the
SHA-256 of the previous entry. Editing or deleting any past line breaks the
chain, and `verify()` reports the first broken sequence number.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Callable

from .. import telemetry

GENESIS = "0" * 64


def _digest(entry: dict) -> str:
    body = {k: entry[k] for k in ("seq", "ts", "agent", "event", "data", "prev")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        self.entries: list[dict] = []
        if path and path.exists():
            self.entries = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def append(self, agent: str, event: str, data: dict | None = None) -> dict:
        prev = self.entries[-1]["hash"] if self.entries else GENESIS
        e = {"seq": len(self.entries), "ts": round(self.clock(), 3), "agent": agent, "event": event, "data": data or {}, "prev": prev}
        e["hash"] = _digest(e)
        self.entries.append(e)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        # the same entry on the current trace span, so a trace and the hash chain can be matched by seq and hash
        telemetry.event(event, {"agent": agent, "audit.seq": e["seq"], "audit.hash": e["hash"][:16], **(data or {})})
        return e

    def verify(self) -> tuple[bool, int | None]:
        prev = GENESIS
        for e in self.entries:
            if e["prev"] != prev or _digest(e) != e["hash"]:
                return False, e["seq"]
            prev = e["hash"]
        return True, None

    def by_event(self, event: str) -> list[dict]:
        return [e for e in self.entries if e["event"] == event]
