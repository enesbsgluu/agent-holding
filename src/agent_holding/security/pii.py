"""Mask personal data and secrets before text is stored, logged or sent.

Detectors validate checksums where the format has one (Turkish ID number,
IBAN mod-97, card Luhn), which keeps ordinary numbers in financial text from
being masked as false positives.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


def _tckn_ok(s: str) -> bool:
    d = [int(c) for c in s]
    if len(d) != 11 or d[0] == 0:
        return False
    d10 = ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10
    return d[9] == d10 and d[10] == sum(d[:10]) % 10


def _luhn_ok(s: str) -> bool:
    digits = [int(c) for c in s if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(digits)):
        if i % 2:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
    return total % 10 == 0


def _iban_ok(s: str) -> bool:
    s = re.sub(r"\s", "", s).upper()
    if not 15 <= len(s) <= 34:
        return False
    rearr = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in rearr)
    return int(num) % 97 == 1


@dataclass(frozen=True)
class Detector:
    kind: str
    pattern: re.Pattern
    check: object = None


DETECTORS = [
    Detector("secret", re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{10,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|AIza[0-9A-Za-z_\-]{30,}|xox[bpa]-[A-Za-z0-9-]{10,})\b")),
    Detector("email", re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b")),
    Detector("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,4})?\b"), _iban_ok),
    Detector("card", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), _luhn_ok),
    Detector("tckn", re.compile(r"\b[1-9]\d{10}\b"), _tckn_ok),
    Detector("phone", re.compile(r"(?<![\w.])(?:\+90|0)\s?5\d{2}\s?\d{3}\s?\d{2}\s?\d{2}\b|(?<![\w.])\+\d{1,3}[\s-]\d{2,4}[\s-]\d{3,4}[\s-]\d{3,4}\b")),
]


def mask_pii(text: str) -> tuple[str, list[str]]:
    found: list[str] = []
    for det in DETECTORS:
        def repl(m: re.Match, det=det) -> str:
            if det.check and not det.check(m.group(0)):
                return m.group(0)
            found.append(det.kind)
            return f"[{det.kind.upper()}]"
        text = det.pattern.sub(repl, text)
    return text, found
