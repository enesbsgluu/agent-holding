"""Canonicalise text before inspection so obfuscation does not hide an instruction.

Handles: Unicode compatibility forms (full-width letters), zero-width and
bidi control characters, common Cyrillic/Greek homoglyphs, letter spacing
("i g n o r e"), leetspeak digits, and base64 payloads (decoded and appended).
"""
from __future__ import annotations

import base64
import binascii
import re
import unicodedata

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "ԁ": "d", "һ": "h", "ӏ": "l", "α": "a", "ο": "o", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "τ": "t",
    "А": "a", "Е": "e", "О": "o", "Р": "p", "С": "c", "Х": "x", "І": "i",
})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_B64 = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
_SPACED = re.compile(r"\b(?:[a-z][ .\-_*]){3,}[a-z]\b")


def _decode_b64(text: str) -> list[str]:
    out = []
    for m in _B64.finditer(text):
        s = m.group(0)
        try:
            raw = base64.b64decode(s + "=" * (-len(s) % 4), validate=True)
        except (binascii.Error, ValueError):
            continue
        try:
            dec = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if sum(ch.isprintable() for ch in dec) / max(len(dec), 1) > 0.9 and re.search(r"[a-zA-Z]{3}", dec):
            out.append(dec)
    return out


def canonical(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    t = t.translate(_HOMOGLYPHS).lower()
    t = _SPACED.sub(lambda m: re.sub(r"[ .\-_*]", "", m.group(0)), t)
    t = re.sub(r"\s+", " ", t)
    return t


def variants(text: str) -> list[str]:
    """Every view of the text the detector should scan: canonical, de-leeted, and decoded payloads."""
    base = canonical(text)
    views = [base]
    deleet = base.translate(_LEET)
    if deleet != base:
        views.append(deleet)
    views.extend(canonical(d) for d in _decode_b64(text))
    return views
