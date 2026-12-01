"""Three memory tiers that are never mixed, plus consolidation and compaction.

  institutional : the holding's own facts and policies. Agents can only PROPOSE
                  additions; a proposal is a level-C ticket a human approves.
  relationship  : what we know about a counterparty or a covered company, written by agents,
                  always with the source it came from.
  task          : the working context of one request; archived when the task ends.

Consolidation moves sourced facts from finished tasks into relationship memory,
merging duplicates and keeping every source. Compaction keeps task memory inside
a budget by folding old turns into a summary that preserves cited facts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..security.pii import mask_pii


@dataclass
class Fact:
    subject: str
    text: str
    sources: list[str]

    @property
    def key(self) -> str:
        return self.subject.lower() + "|" + re.sub(r"\W+", " ", self.text.lower()).strip()


@dataclass
class Memory:
    institutional: dict[str, Fact] = field(default_factory=dict)
    relationship: dict[str, Fact] = field(default_factory=dict)
    task: list[dict] = field(default_factory=list)          # {"role", "text", "sources"}
    archive: list[list[dict]] = field(default_factory=list)

    # -- task tier ---------------------------------------------------------
    def note(self, role: str, text: str, sources: list[str] | None = None) -> None:
        masked, _ = mask_pii(text)                            # personal data never rests unmasked
        self.task.append({"role": role, "text": masked, "sources": sources or []})

    def compact(self, max_chars: int, keep_last: int = 2) -> bool:
        """Fold older turns into one summary turn when the task context exceeds max_chars."""
        if sum(len(t["text"]) for t in self.task) <= max_chars or len(self.task) <= keep_last:
            return False
        old, recent = self.task[:-keep_last], self.task[-keep_last:]
        kept, sources = [], []
        for t in old:
            for s in re.split(r"(?<=[.;])\s+", t["text"]):
                if t["sources"] and re.search(r"\d", s):  # cited, numeric statements survive compaction
                    kept.append(s.strip())
            sources.extend(t["sources"])
        summary = "Earlier context (compacted): " + (" ".join(dict.fromkeys(kept)) or "no cited facts.")
        self.task = [{"role": "summary", "text": summary, "sources": list(dict.fromkeys(sources))}] + recent
        return True

    def end_task(self) -> list[dict]:
        done, self.task = self.task, []
        self.archive.append(done)
        return done

    # -- consolidation -----------------------------------------------------
    def consolidate(self, facts: list[Fact]) -> int:
        """Merge sourced facts into relationship memory; unsourced facts are dropped."""
        added = 0
        for f in facts:
            if not f.sources:
                continue
            masked, _ = mask_pii(f.text)
            f = Fact(f.subject, masked, list(f.sources))
            cur = self.relationship.get(f.key)
            if cur:
                cur.sources = list(dict.fromkeys(cur.sources + f.sources))
            else:
                self.relationship[f.key] = f
                added += 1
        return added

    # -- institutional tier ------------------------------------------------
    def propose_institutional(self, fact: Fact, gate) -> object:
        """Agents cannot write here; the write is wrapped in a level-C approval."""
        def write(_payload: dict, fact=fact):
            self.institutional[fact.key] = fact
            return fact.key
        return gate.request("governance", "propose_institutional_fact", {"subject": fact.subject, "text": fact.text}, write)
