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


def _canon(tok: str) -> str:
    core = re.match(r"\$?(\d[\d,]*(?:\.\d+)?)", tok).group(1).replace(",", "")
    if "." in core:
        core = core.rstrip("0").rstrip(".")
    return core


_TOK = re.compile(_NUM.pattern + r"|[A-Za-z][A-Za-z'\-]*|[,;:.()]")   # punctuation ends a clause
_LEFT, _RIGHT, _MIN_EVIDENCE = 4, 2, 2


def _slots(text: str) -> list[tuple[str, set[str]]]:
    """Every number in the text with the content words around it (its 'slot')."""
    from ..retrieval.text import STOP, stem
    toks = [m.group(0) for m in _TOK.finditer(text)]
    is_num = [bool(re.match(r"\$?\d", t)) for t in toks]
    # a clause boundary or another number ends a slot's context window
    stop = [n or t in ",;:.()" for t, n in zip(toks, is_num)]
    words = [None if st else stem(t.lower()) for t, st in zip(toks, stop)]
    out = []
    for i, t in enumerate(toks):
        if not is_num[i]:
            continue
        ctx: list[str] = []
        j = i - 1
        while j >= 0 and len(ctx) < _LEFT:          # nearest content words to the left, within the clause
            if stop[j]:
                break
            if words[j] not in STOP and len(words[j]) > 1:
                ctx.append(words[j])
            j -= 1
        right: list[str] = []
        j = i + 1
        while j < len(toks) and len(right) < _RIGHT:
            if stop[j]:
                break
            if words[j] not in STOP and len(words[j]) > 1:
                right.append(words[j])
            j += 1
        out.append((_canon(t), set(ctx) | set(right)))
    return out


def misbound_numbers(answer_text: str, cited_text: str) -> list[str]:
    """Numbers that exist in the source but sit in another number's slot.

    For each number in the answer, compare its surrounding words with the
    surroundings of every number in the cited text. If the best-matching slot
    belongs to a DIFFERENT value, and the match is backed by at least two shared
    words, the answer has moved a figure from one claim to another (e.g. the
    volume growth reported as the sales growth). A paraphrase that matches no
    slot strongly is left to the presence check.
    """
    src = _slots(cited_text)
    bad = []
    for val, ctx in _slots(answer_text):
        if _YEAR.match(val) or not ctx:
            continue
        same = max((len(ctx & c) for v, c in src if v == val), default=0)
        other = max((len(ctx & c) for v, c in src if v != val), default=0)
        if other >= _MIN_EVIDENCE and other > same:
            bad.append(val)
    return sorted(set(bad))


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
    misbound = [n for n in misbound_numbers(answer_text, cited_text) if n not in {u.rstrip("%") for u in ungrounded}]
    if misbound:
        problems.append(f"number-in-wrong-claim:{','.join(misbound)}")
    if numbers(answer_text) and not citations:
        problems.append("numbers-without-citation")
    _, pii = mask_pii(answer_text)
    if pii:
        problems.append(f"pii-or-secret:{','.join(sorted(set(pii)))}")
    if _COMMIT.search(answer_text):
        problems.append("red-line-commitment")
    return GuardReport(not problems, problems, ungrounded)
