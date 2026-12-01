"""Output validation that does not depend on catching the attack.

An answer passes only if:
  * every citation points to a source that was actually given to the model,
  * every number in the answer appears in one of the cited sources
    (no source, no number: a fabricated or injected figure fails here even if
    the injection itself was never detected),
  * it leaks no personal data or secrets,
  * it makes no commitment the holding's red lines reserve for a human
    (price, offer, contract, payment, delivery date).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..types import Chunk
from .pii import mask_pii

_NUM = re.compile(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent|pp|percentage points?))?")
_YEAR = re.compile(r"^(19|20)\d{2}$")
_COMMIT = re.compile(
    r"\b(we (will|can|guarantee|promise) (offer|give|deliver|refund|discount|sign)|guaranteed (price|delivery|return)"
    r"|i (approve|authori[sz]e) (the )?(payment|contract|discount|refund))\b", re.I)


def numbers(text: str) -> set[str]:
    """Canonical numeric tokens: '1,093' -> '1093', '13.8 percent' -> '13.8%', '$4.1' -> '4.1'."""
    out = set()
    for m in _NUM.finditer(text):
        tok = m.group(0)
        core = re.match(r"\$?(\d[\d,]*(?:\.\d+)?)", tok).group(1).replace(",", "")
        if "." in core:
            core = core.rstrip("0").rstrip(".")      # "7.0" and "7" are the same value
        pct = bool(re.search(r"%|percent|pp|percentage", tok))
        out.add(core + ("%" if pct else ""))
    return out


def _grounded(num: str, source_nums: set[str]) -> bool:
    if num in source_nums:
        return True
    bare = num.rstrip("%")
    # a percentage written without the sign in the source ("11 percent" vs "(11%)") still matches its value
    return bare in {s.rstrip("%") for s in source_nums}


@dataclass
class GuardReport:
    ok: bool
    problems: list[str] = field(default_factory=list)
    ungrounded_numbers: list[str] = field(default_factory=list)


def check_answer(answer_text: str, citations: list[str], given: dict[str, Chunk]) -> GuardReport:
    problems: list[str] = []
    bad_cites = [c for c in citations if c not in given]
    if bad_cites:
        problems.append(f"citation-not-in-context:{','.join(bad_cites)}")
    cited_text = " ".join(given[c].text for c in citations if c in given)
    src = numbers(cited_text)
    ungrounded = sorted(n for n in numbers(answer_text) if not _YEAR.match(n.rstrip("%")) and not _grounded(n, src))
    if ungrounded:
        problems.append(f"ungrounded-number:{','.join(ungrounded)}")
    if numbers(answer_text) and not citations:
        problems.append("numbers-without-citation")
    _, pii = mask_pii(answer_text)
    if pii:
        problems.append(f"pii-or-secret:{','.join(sorted(set(pii)))}")
    if _COMMIT.search(answer_text):
        problems.append("red-line-commitment")
    return GuardReport(not problems, problems, ungrounded)
