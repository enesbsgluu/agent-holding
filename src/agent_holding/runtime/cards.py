"""The runtime file rendered by qanatone-agents: every card, with its never items resolved to enforcement.

`config/cards/runtime.yaml` is copied from qanatone-agents (`generated/holding/runtime.yaml`) at the commit in
`runtime.source.json`. The loader refuses a file whose SHA-256 differs from the sidecar: a hand edit to an
agent's authority must go through the cards, their linter and a new copy.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..checks import CATALOGUE, PLANNED, CheckSpec

CONFIG = Path(__file__).resolve().parents[3] / "config" / "cards"
FORMAT = "agent-holding-runtime/1"


class CardFileError(ValueError):
    pass


@dataclass(frozen=True)
class NeverItem:
    text: str
    absent: str | None = None
    only_c: str | None = None
    checks: tuple[str, ...] = ()
    review: str | None = None
    scope: str = "output"         # output | subject (a reviewer's checks run on the text under review)

    @property
    def built_checks(self) -> tuple[str, ...]:
        return tuple(c for c in self.checks if c in CATALOGUE)

    @property
    def enforced_by_code(self) -> bool:
        return bool(self.absent or self.only_c or self.built_checks)


@dataclass(frozen=True)
class CardSpec:
    id: str
    department: str
    model_tier: str
    actions: dict[str, str]
    tools: tuple[str, ...]
    never: tuple[NeverItem, ...]
    requires_source: bool
    numbers: str                       # from_sources_only | none
    when_unknown: str
    output_format: str
    sections: tuple[str, ...]
    shadow_weeks: int
    max_correction_rate: float
    budget_tokens: int
    kill_switch_owner: str
    escalates_to: str
    rubric: tuple[str, ...] = field(default=())

    def checks(self) -> list[CheckSpec]:
        """The built checks this card's output must pass: from its never items, its evidence rules and its
        output contract. Planned checks are not run (they are counted in the coverage report)."""
        ids: list[str] = []
        for item in self.never:
            if item.scope == "output":
                ids += item.built_checks
        if self.requires_source:
            ids.append("evidence.citations")
        if self.numbers == "from_sources_only":
            ids.append("evidence.numbers")
        if self.sections:
            ids.append("shape.sections")
        seen: set[str] = set()
        return [CheckSpec(i) for i in ids if not (i in seen or seen.add(i))]

    def subject_checks(self) -> list[CheckSpec]:
        """Checks on the text under review, run when the reply asks to approve it."""
        ids = [c for item in self.never if item.scope == "subject" for c in item.built_checks]
        return [CheckSpec(i) for i in dict.fromkeys(ids)]


@dataclass(frozen=True)
class Runtime:
    cards: dict[str, CardSpec]
    humans: tuple[str, ...]
    level_c_actions: tuple[str, ...]
    commit: str
    sha256: str

    def coverage(self) -> dict[str, int]:
        """How the never items are enforced, over all cards (docs/RUNTIME.md acceptance criterion 5)."""
        out = {"items": 0, "code": 0, "code_and_review": 0, "planned_check": 0, "review": 0}
        for card in self.cards.values():
            for item in card.never:
                out["items"] += 1
                if item.enforced_by_code:
                    out["code_and_review" if item.review else "code"] += 1
                elif item.checks:
                    out["planned_check"] += 1
                else:
                    out["review"] += 1
        return out

    def authority(self) -> dict:
        """The cards in AuthorityGate's format (agents.<id>.actions, kill_switch_owner)."""
        return {cid: {"actions": dict(c.actions), "kill_switch_owner": c.kill_switch_owner}
                for cid, c in self.cards.items()}


def _card(cid: str, a: dict) -> CardSpec:
    never = tuple(NeverItem(text=i["text"], absent=i.get("absent"), only_c=i.get("only_c"),
                            checks=tuple(i.get("checks", [])), review=i.get("review"),
                            scope=i.get("scope", "output")) for i in a["never"])
    for item in never:
        unknown = set(item.checks) - set(CATALOGUE) - set(PLANNED)
        if unknown:
            raise CardFileError(f"{cid}: never '{item.text}' names unknown checks {sorted(unknown)}")
    ev, out, sm = a["evidence"], a["output"], a["shadow_mode"]
    return CardSpec(
        id=cid, department=a["department"], model_tier=a["model_tier"], actions=dict(a["actions"]),
        tools=tuple(a.get("tools", [])), never=never, requires_source=bool(ev["requires_source"]),
        numbers=ev.get("numbers", "none"), when_unknown=ev.get("when_unknown", ""),
        output_format=out["format"], sections=tuple(out.get("sections", [])),
        shadow_weeks=int(sm["weeks"]), max_correction_rate=float(sm["max_correction_rate"]),
        budget_tokens=int(a.get("budget_tokens", 0)), kill_switch_owner=a["kill_switch_owner"],
        escalates_to=a.get("escalates_to", ""), rubric=tuple(a.get("rubric", [])))


def load_runtime(path: Path | None = None, source: Path | None = None) -> Runtime:
    path = path or CONFIG / "runtime.yaml"
    source = source or path.with_name(path.stem + ".source.json")
    raw = path.read_bytes()
    meta = json.loads(source.read_text(encoding="utf-8"))
    digest = hashlib.sha256(raw).hexdigest()
    if digest != meta["sha256"]:
        raise CardFileError(f"{path.name}: sha256 {digest[:12]} differs from the recorded copy "
                            f"{meta['sha256'][:12]}; copy it again from qanatone-agents, do not edit it")
    doc = yaml.safe_load(raw.decode("utf-8"))
    if doc.get("format") != FORMAT:
        raise CardFileError(f"{path.name}: format {doc.get('format')!r}, expected {FORMAT!r}")
    cards = {cid: _card(cid, a) for cid, a in doc["agents"].items()}
    return Runtime(cards=cards, humans=tuple(doc["humans"]), level_c_actions=tuple(doc["level_c_actions"]),
                   commit=meta["commit"], sha256=digest)
