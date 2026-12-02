"""Phrase matching that works for Turkish.

Turkish adds suffixes to a stem ("garanti" -> "garantisi", "garantili"), so a whole-word match
misses most uses. A phrase ending in * matches any word that starts with it; any other phrase
matches whole words. Proper names take their suffix after an apostrophe ("Starbucks'tan"), which is
not a word character, so they match as whole words. Same rules as n8n-creative-ops' guardrails.js.
"""
from __future__ import annotations

import re

_WORD = re.compile(r"[\w]", re.UNICODE)


def tr_lower(s: str) -> str:
    """Lowercase with Turkish dotted and dotless i: 'I' -> 'ı', 'İ' -> 'i'."""
    return s.replace("I", "ı").replace("İ", "i").lower()


def has_phrase(text: str, phrase: str) -> bool:
    t = tr_lower(text)
    stem = phrase.endswith("*")
    p = tr_lower(phrase[:-1] if stem else phrase)
    if not p:
        return False
    i = t.find(p)
    while i >= 0:
        before = t[i - 1] if i > 0 else " "
        after = t[i + len(p)] if i + len(p) < len(t) else " "
        if not _WORD.match(before) and (stem or not _WORD.match(after)):
            return True
        i = t.find(p, i + 1)
    return False


def found(text: str, phrases: list[str]) -> list[str]:
    """The phrases (without the trailing *) that occur in the text, in list order."""
    return [p.rstrip("*") for p in phrases if has_phrase(text, p)]
