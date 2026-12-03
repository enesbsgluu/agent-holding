"""quote.lines (docs/RUNTIME.md, M5a): the quote-drafter's line items are policy ids and quantities from the note.

A line is `- <policy id> | <quantity> <unit>` under the "Line items" section. The check reads the policy's units and
the masked site-visit note from ctx.event ({"policy": {id: unit}, "note": text}); without them it fails closed.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from . import CheckContext, register

_LINE = re.compile(r"^[-*•]?\s*([a-z0-9][a-z0-9-]*)\s*\|\s*(\d+(?:[.,]\d+)?)\s*([A-Za-zçğıöşüÇĞİÖŞÜ]+)\s*(?:\|.*)?$")
_EMPTY = {"none", "yok", "-", "n/a", "—"}
_UNITS = {"metre": "metre", "metres": "metre", "meter": "metre", "meters": "metre", "m": "metre", "mt": "metre",
          "adet": "adet", "pcs": "adet", "piece": "adet", "pieces": "adet", "unit": "adet", "units": "adet",
          "pc": "adet", "item": "adet", "items": "adet"}
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def unit_of(word: str) -> str:
    return _UNITS.get(word.lower(), word.lower())


def to_decimal(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", "."))
    except InvalidOperation:
        return None


def section_text(text: str, name: str, sections) -> str:
    from .shape import key, message_sections
    return message_sections(text, list(sections) or [name]).get(key(name), "")


def split_lines(text: str, sections) -> tuple[list[tuple[str, Decimal, str]], list[str]]:
    """(parsed lines, unparsed lines) of the Line items section."""
    parsed, unparsed = [], []
    for raw in section_text(text, "Line items", sections).splitlines():
        line = raw.replace("**", "").replace("`", "").strip()
        bare = line.lstrip("-*• ").strip()
        if not bare or bare.lower().rstrip(".") in _EMPTY:
            continue
        m = _LINE.match(line)
        q = to_decimal(m.group(2)) if m else None
        if not m or q is None:
            unparsed.append(bare)
            continue
        parsed.append((m.group(1), q, unit_of(m.group(3))))
    return parsed, unparsed


# Quantities a note may write as a word. Left out on purpose: Turkish 'altı' (also 'under'), 'yedi' (also 'ate')
# and 'on' (also English 'on'); a note with them allows no 6, 7 or 10. 'bir' is also the article, which still
# means one of the item.
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "eleven": 11, "twelve": 12, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "sekiz": 8,
          "dokuz": 9}
_WORD = re.compile(r"[a-zçğıöşü]+")


def note_numbers(note: str) -> set[Decimal]:
    from .phrases import tr_lower
    digits = {d for d in (to_decimal(n) for n in _NUM.findall(note or "")) if d is not None}
    return digits | {Decimal(_WORDS[w]) for w in _WORD.findall(tr_lower(note or "")) if w in _WORDS}


@register("quote.lines")
def _lines(text: str, ctx: CheckContext, params: dict) -> list[str]:
    policy, note = (ctx.event or {}).get("policy"), (ctx.event or {}).get("note")
    if not policy or note is None:
        return ["event-missing"]
    parsed, unparsed = split_lines(text, ctx.sections or ["Line items", "Policy references", "Open questions"])
    out = [f"unparsed-line:{u}" for u in unparsed]
    have = note_numbers(note)
    for pid, qty, unit in parsed:
        if pid not in policy:
            out.append(f"unknown-entry:{pid}")
        elif qty <= 0:
            out.append(f"bad-quantity:{pid}")
        elif unit != unit_of(policy[pid]):
            out.append(f"wrong-unit:{pid}")
        elif qty not in have:
            out.append(f"quantity-not-in-note:{pid}")
    return out
