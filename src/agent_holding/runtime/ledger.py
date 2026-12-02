"""Shadow ledger: what an agent drafted and what a person actually sent (docs/RUNTIME.md "Shadow mode").

correction rate = (edited + rejected) / total, over the card's window (`shadow_mode.weeks`). It is reported in
total and per segment (a total can hide one segment that is always wrong), and, when other cards are given as
peers, with a Buhlmann credibility weight Z = n / (n + K) estimated from the ledger itself, so a rate from a
handful of drafts is pulled toward the peers instead of being trusted at face value
(the knowledge layer's measurement.yaml, actuarial_evaluation.credibility).

An agent goes live only when its rate is under the card's `max_correction_rate`, and going live is itself a
level-C decision: a person approves the ticket.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..holding.authority import AuthorityGate, Decision
from .cards import CardSpec

WEEK = 7 * 86400.0


@dataclass(frozen=True)
class Entry:
    card: str
    draft_id: str
    outcome: str          # sent | edited | rejected
    segment: str
    at: float


@dataclass(frozen=True)
class Report:
    card: str
    n: int
    corrected: int
    rate: float | None
    segments: dict[str, tuple[int, int, float]]
    z: float | None = None
    credible_rate: float | None = None


def _norm(s: str) -> str:
    return " ".join(s.split())


@dataclass
class ShadowLedger:
    path: Path | None = None
    clock: Callable[[], float] = time.time
    entries: list[Entry] = field(default_factory=list)
    live: set[str] = field(default_factory=set)

    def __post_init__(self):
        if self.path and Path(self.path).exists():
            for line in Path(self.path).read_text(encoding="utf-8").splitlines():
                d = json.loads(line)
                if d.get("type") == "live":
                    self.live.add(d["card"])
                else:
                    self.entries.append(Entry(d["card"], d["draft_id"], d["outcome"], d["segment"], d["at"]))

    def _write(self, d: dict) -> None:
        if self.path:
            with Path(self.path).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")

    def record(self, card: str, draft_id: str, draft: str, sent: str | None, *, segment: str = "all",
               at: float | None = None) -> Entry:
        """`sent` is what the person sent: the same text (after whitespace) = sent, other text = edited,
        None = rejected."""
        if sent is not None and not isinstance(sent, str):
            raise TypeError("sent must be the text a person sent, or None for a rejection")
        outcome = "rejected" if sent is None else ("sent" if _norm(sent) == _norm(draft) else "edited")
        e = Entry(card, draft_id, outcome, segment, self.clock() if at is None else at)
        self.entries.append(e)
        self._write({"type": "draft", **e.__dict__})
        return e

    def _window(self, card_id: str, weeks: int) -> list[Entry]:
        since = self.clock() - max(weeks, 1) * WEEK
        return [e for e in self.entries if e.card == card_id and e.at >= since]

    @staticmethod
    def _rate(es: list[Entry]) -> tuple[int, int, float | None]:
        n = len(es)
        c = sum(1 for e in es if e.outcome != "sent")
        return n, c, (c / n if n else None)

    def report(self, card: CardSpec, peers: list[str] | None = None) -> Report:
        es = self._window(card.id, card.shadow_weeks)
        n, c, rate = self._rate(es)
        segs: dict[str, tuple[int, int, float]] = {}
        for seg in sorted({e.segment for e in es}, key=lambda s: [x.segment for x in es].index(s)):
            sn, sc, sr = self._rate([e for e in es if e.segment == seg])
            segs[seg] = (sn, sc, sr)
        z = cred = None
        if peers and n:
            groups = {p: self._rate(self._window(p, card.shadow_weeks)) for p in set(peers) | {card.id}}
            z, cred = _buhlmann(groups, card.id)
        return Report(card.id, n, c, rate, segs, z, cred)

    def propose_live(self, card: CardSpec, gate: AuthorityGate, peers: list[str] | None = None) -> Decision:
        r = self.report(card, peers)
        if not r.n:
            return Decision("denied", None, reason=f"{card.id}: no drafts in the last {card.shadow_weeks} weeks")
        rate = r.credible_rate if r.credible_rate is not None else r.rate
        if rate >= card.max_correction_rate:
            return Decision("denied", None, reason=f"{card.id}: correction rate {rate:.3f} is not under "
                                                   f"{card.max_correction_rate}")

        def go_live(payload: dict) -> str:
            self.live.add(payload["card"])
            self._write({"type": "live", "card": payload["card"], "at": self.clock()})
            return "live"

        t = gate.queue.add("governance", "go_live", {"card": card.id, "rate": rate, "n": r.n}, go_live)
        gate.audit.append("governance", "action.queued", {"action": "go_live", "card": card.id, "ticket": t.id,
                                                          "rate": round(rate, 4), "n": r.n})
        gate.notify(f"approval needed: #{t.id} {card.id} go live (correction rate {rate:.3f} over {r.n} drafts)")
        return Decision("queued", "C", ticket=t.id)


def _buhlmann(groups: dict[str, tuple[int, int, float | None]], target: str) -> tuple[float | None, float | None]:
    """Buhlmann-Straub for proportions: within-card variance s2 from each card's p(1-p), between-card variance a
    by the method of moments. a <= 0 means the cards do not differ beyond noise: Z = 0 (use the collective)."""
    g = {k: v for k, v in groups.items() if v[0] > 0}
    if len(g) < 2 or target not in g:
        return None, None
    N = sum(n for n, _, _ in g.values())
    pbar = sum(c for _, c, _ in g.values()) / N
    dof = sum(n - 1 for n, _, _ in g.values())
    if dof <= 0:
        return None, None
    s2 = sum(n * p * (1 - p) for n, _, p in g.values()) / dof
    denom = N - sum(n * n for n, _, _ in g.values()) / N
    a = (sum(n * (p - pbar) ** 2 for n, _, p in g.values()) - (len(g) - 1) * s2) / denom if denom > 0 else 0.0
    if a <= 0:
        zs = {k: 0.0 for k in g}
    elif s2 == 0:
        zs = {k: 1.0 for k in g}
    else:
        K = s2 / a
        zs = {k: n / (n + K) for k, (n, _, _) in g.items()}
    zsum = sum(zs.values())
    mu = sum(zs[k] * g[k][2] for k in g) / zsum if zsum > 0 else pbar
    n_t, _, p_t = g[target]
    z = zs[target]
    return z, z * p_t + (1 - z) * mu
