from __future__ import annotations

import re

STOP = frozenset(
    """a an and are as at be been but by did do does for from had has have how in into is it its of on or our
    over than that the their them they this to up was were what when where which while who why will with
    we you your company s""".split()
)

_TOKEN = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*%?")


def tokenize(text: str) -> list[str]:
    """Lowercase word and number tokens; numbers keep decimals and a trailing % ("13.8%")."""
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP]


def stem(tok: str) -> str:
    """A deliberately small suffix stripper: enough to join increase/increased/increases."""
    if tok[0].isdigit() or len(tok) <= 4:
        return tok
    for suf in ("ations", "ation", "ings", "ing", "ies", "ied", "es", "ed", "ly", "s"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[: -len(suf)]
    return tok


def terms(text: str) -> list[str]:
    return [stem(t) for t in tokenize(text)]
