"""Progressive disclosure of skills.

Only each skill's name, description and trigger words are loaded up front (a
few lines). The full instructions are read from disk and put into the prompt
only when a request matches the skill, so unused expertise costs no tokens.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class SkillCard:
    name: str
    description: str
    triggers: tuple[str, ...]
    path: Path


class SkillLibrary:
    def __init__(self, folder: Path = ROOT / "skills"):
        self.cards: list[SkillCard] = []
        for p in sorted(folder.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            m = re.match(r"---\n(.*?)\n---\n", text, re.S)
            meta = yaml.safe_load(m.group(1)) if m else {}
            self.cards.append(SkillCard(meta["name"], meta["description"], tuple(meta.get("triggers", [])), p))

    def index(self) -> str:
        return "\n".join(f"- {c.name}: {c.description}" for c in self.cards)

    def match(self, request: str) -> SkillCard | None:
        q = request.lower()
        best = max(self.cards, key=lambda c: sum(t in q for t in c.triggers), default=None)
        return best if best and any(t in q for t in best.triggers) else None

    def load(self, card: SkillCard) -> str:
        text = card.path.read_text(encoding="utf-8")
        return re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S).strip()
