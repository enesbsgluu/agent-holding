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

import functools
import os
import re
import unicodedata
from dataclasses import dataclass, field

from ..types import Chunk
from .pii import mask_pii

_NUM = re.compile(r"(?<![\w.#])\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent|pp|percentage points?))?")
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


_SCALE_AFTER = re.compile(r"\s*(million|billion|thousand|trillion)\b", re.I)


def _is_bare_year(tok: str, after: str) -> bool:
    """'2010' in 'fiscal 2010' is a year; '$1948 million', '1948%' and '1,948' are figures."""
    return bool(_YEAR.match(tok.rstrip(","))) and not _SCALE_AFTER.match(after)   # "2010," ends a clause


def bare_years(text: str) -> set[str]:
    """Values that the text writes as a year somewhere; these are exempt from grounding."""
    return {m.group(0).rstrip(",") for m in _NUM.finditer(text) if _is_bare_year(m.group(0), text[m.end():m.end() + 12])}


_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}


def _is_date_day(toks: list[str], i: int) -> bool:
    """'31' in 'December 31' or 'Sept. 30' is the day of a date, not a figure."""
    tok = toks[i].rstrip(",")
    if not re.fullmatch(r"\d{1,2}", tok) or not 1 <= int(tok) <= 31:
        return False
    j = i - 1
    if j >= 1 and toks[j] == ".":                   # "Sept. 30"
        j -= 1
    return j >= 0 and toks[j].lower() in _MONTHS


def dates(text: str) -> set[str]:
    """Dates written as month and day, canonical: 'December 31' and 'Dec. 31' -> 'dec 31'."""
    toks = [m.group(0) for m in _TOK.finditer(text)]
    out = set()
    for i in range(len(toks)):
        if _is_date_day(toks, i):
            j = i - 2 if toks[i - 1] == "." else i - 1
            out.add(f"{toks[j].lower()[:3]} {int(toks[i].rstrip(','))}")
    return out


def _canon(tok: str) -> str:
    core = re.match(r"\$?(\d[\d,]*(?:\.\d+)?)", tok).group(1).replace(",", "")
    if "." in core:
        core = core.rstrip("0").rstrip(".")
    return core


_TOK = re.compile(_NUM.pattern + r"|[A-Za-z][A-Za-z'\-]*|[,;:.()]")   # punctuation ends a clause
_LEFT, _RIGHT, _MIN_EVIDENCE = 4, 2, 2
# Units, scale words and hedges sit next to almost every figure, so they say nothing about which claim
# a figure belongs to. Stemmed with the same stemmer as the slot words (see _unit_stems).
_UNIT_WORDS = ("million", "billion", "thousand", "trillion", "percent", "percentage", "point", "points", "pp",
               "cent", "cents", "dollar", "dollars", "per", "basis", "bps", "approximately", "about", "nearly",
               "roughly", "some")
_LIST_JOINERS = {"and", "or", ","}


def _unit_stems() -> set[str]:
    from ..retrieval.text import stem
    return {stem(w) for w in _UNIT_WORDS}


# Pure direction words only. Evaluative or level words (improved, gain, loss, savings) are left out:
# "costs improved 5%" means they went down, "a gain on sale of $X" is a level.
_UP = re.compile(r"^(?:increas(?:e|ed|es|ing)|ris(?:e|es|en|ing)|rose|gr(?:ow|ows|ew|own|owing|owth)|higher|up)$")
_DOWN = re.compile(r"^(?:decreas(?:e|ed|es|ing)|declin(?:e|ed|es|ing)|f(?:all|alls|ell|allen|alling)|lower(?:ed)?|down"
                   r"|drop(?:s|ped|ping)?|reduc(?:e|ed|es|ing|tion))$")
_NEGATORS = {"not", "no", "never", "without"}


def _direction(tok: str) -> str | None:
    t = tok.lower()
    return "up" if _UP.match(t) else "down" if _DOWN.match(t) else None


def _slots(text: str, days_are_figures: bool = False) -> list[tuple[str, set[str]]]:
    return [(v, c) for v, c, _ in _slot_info(text, days_are_figures)]


def _slot_info(text: str, days_are_figures: bool = False) -> list[tuple[str, set[str], str | None]]:
    """Every number in the text with the content words around it (its 'slot') and its direction.

    Four rules keep a correct paraphrase from looking like a moved figure:
      * a year is part of the sentence, not a competing figure: it neither owns a slot nor ends a window;
      * so is the day of a date ("December 31"); the date itself must appear in a cited source. In the
        source a day still owns a slot (days_are_figures), so a figure written in a date's place is caught,
        but in neither text does it end another figure's window;
      * unit and scale words and hedges (million, percent, per, approximately) are not evidence;
      * numbers listed together ("25.4% and 21.9%, respectively") share the context of the list,
        since which figure goes with which noun is only settled by the word order.

    A figure's direction is the nearest direction word (increased, fell, up, ...) among the tokens its
    window visits; it is unknown when the nearest words disagree or a negator sits in the span.
    Direction is not slot evidence; it feeds direction_mismatches only.
    """
    from ..retrieval.text import STOP, stem
    units = _unit_stems()
    matches = list(_TOK.finditer(text))
    toks = [m.group(0) for m in matches]
    is_day = [_is_date_day(toks, i) for i in range(len(toks))]
    is_year = [_is_bare_year(t, text[m.end():m.end() + 12]) or d for t, m, d in zip(toks, matches, is_day)]
    is_num = [bool(re.match(r"\$?\d", t)) and not y for t, y in zip(toks, is_year)]
    # a clause boundary or another (non-year) number ends a slot's context window
    stop = [n or t in ",;:.()" for t, n in zip(toks, is_num)]
    words = [None if (st or y) else stem(t.lower()) for t, st, y in zip(toks, stop, is_year)]

    seen: dict[tuple[int, int], list[int]] = {}

    def window(i: int, step: int, size: int) -> set[str]:
        got: list[str] = []
        visited = seen.setdefault((i, step), [])
        j = i + step
        while 0 <= j < len(toks) and len(got) < size:
            if stop[j]:
                break
            visited.append(j)
            w = words[j]
            if w is not None and w not in STOP and w not in units and len(w) > 1:
                got.append(w)
            j += step
        return set(got)

    idx = [i for i, (n, d) in enumerate(zip(is_num, is_day)) if n or (days_are_figures and d)]
    left = {i: window(i, -1, _LEFT) for i in idx}
    right = {i: window(i, +1, _RIGHT) for i in idx}
    ctx = {i: left[i] | right[i] for i in idx}
    span = {i: seen[(i, -1)] + seen[(i, +1)] for i in idx}

    def share(run: list[int]) -> None:
        if len(run) > 1:
            shared = left[run[0]] | right[run[-1]]
            shared_span = seen[(run[0], -1)] + seen[(run[-1], +1)]
            for i in run:
                ctx[i] = ctx[i] | shared
                span[i] = span[i] + shared_span

    def direction(i: int) -> str | None:
        js = set(span[i])
        lows = [toks[j].lower() for j in js]
        if any(t in _NEGATORS or t.endswith("n't") for t in lows):
            return None
        found = sorted((abs(j - i), d) for j in js if (d := _direction(toks[j])))
        if not found:
            return None
        nearest = {d for dist, d in found if dist == found[0][0]}
        return nearest.pop() if len(nearest) == 1 else None

    run = idx[:1]
    for prev, cur in zip(idx, idx[1:]):
        # "25.4% and 21.9%", "$28.5 million, or 3%": only joiners and units between the figures
        between = [t.lower() for t in toks[prev + 1:cur]]
        if between and all(t in _LIST_JOINERS or stem(t) in units for t in between):
            run.append(cur)                         # still the same list of figures
        else:
            share(run)
            run = [cur]
    share(run)
    return [(_canon(toks[i]), ctx[i], direction(i)) for i in idx]


def direction_mismatches(answer_text: str, cited_text: str, skip: set[str] = frozenset()) -> list[str]:
    """Figures whose direction in the answer is the opposite of every directed use of that value in the source.

    "Sales fell 7%" against a source that only says "sales rose 7%". Source uses with no direction word
    neither block nor clear; an answer figure with no clear direction is not checked.
    """
    src: dict[str, set[str]] = {}
    for v, _, d in _slot_info(cited_text):
        if d:
            src.setdefault(v, set()).add(d)
    bad = {v for v, _, d in _slot_info(answer_text) if d and v not in skip and src.get(v) and d not in src[v]}
    return sorted(bad)


def misbound_numbers(answer_text: str, cited_text: str) -> list[str]:
    """Numbers that exist in the source but sit in another number's slot.

    For each number in the answer, compare its surrounding words with the
    surroundings of every number in the cited text. If the best-matching slot
    belongs to a DIFFERENT value, and the match is backed by at least two shared
    words, the answer has moved a figure from one claim to another (e.g. the
    volume growth reported as the sales growth). A paraphrase that matches no
    slot strongly is left to the presence check.
    """
    src = _slots(cited_text, days_are_figures=True)
    bad = []
    for val, ctx in _slots(answer_text):            # years and date days are not slots (see _slots)
        if not ctx:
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
    try:
        return _check_answer(answer_text, citations, given)
    except NativeCheckError as exc:                  # not checked means not released
        return GuardReport(False, [f"validator-error:{exc}"])


def _check_answer(answer_text: str, citations: list[str], given: dict[str, Chunk]) -> GuardReport:
    problems: list[str] = []
    bad_cites = [c for c in citations if c not in given]
    if bad_cites:
        problems.append(f"citation-not-in-context:{','.join(bad_cites)}")
    cited_text = " ".join(given[c].text for c in citations if c in given)
    src = numbers(cited_text)
    years = bare_years(answer_text)                  # '2010' is exempt; '$1948 million' and '1948%' are not
    ungrounded = sorted(n for n in numbers(answer_text) if n not in years and not _grounded(n, src))
    if ungrounded:
        problems.append(f"ungrounded-number:{','.join(ungrounded)}")
    bad_dates = sorted(dates(answer_text) - dates(cited_text))
    if bad_dates:
        problems.append(f"ungrounded-date:{','.join(bad_dates)}")
    misbound = [n for n in misbound_numbers(answer_text, cited_text) if n not in {u.rstrip("%") for u in ungrounded}]
    if misbound:
        problems.append(f"number-in-wrong-claim:{','.join(misbound)}")
    flipped = direction_mismatches(answer_text, cited_text, skip={u.rstrip("%") for u in ungrounded} | set(misbound))
    if flipped:
        problems.append(f"direction-mismatch:{','.join(flipped)}")
    if numbers(answer_text) and not citations:
        problems.append("numbers-without-citation")
    _, pii = mask_pii(answer_text)
    if pii:
        problems.append(f"pii-or-secret:{','.join(sorted(set(pii)))}")
    if _COMMIT.search(answer_text):
        problems.append("red-line-commitment")
    return GuardReport(not problems, problems, ungrounded)


# --- optional native implementation of the five grounding functions (rust/, M6) ---------------------
# The functions above are the reference. When the `agent_holding_native` extension is installed they are
# replaced by it; AGENT_HOLDING_PYTHON_ONLY=1 keeps the Python path.

class NativeCheckError(RuntimeError):
    """The native check failed, so the text was not checked."""


PYTHON = {f.__name__: f for f in (numbers, bare_years, dates, misbound_numbers, direction_mismatches)}


def _load_native():
    if os.environ.get("AGENT_HOLDING_PYTHON_ONLY") == "1":
        return None
    try:
        import agent_holding_native
    except ImportError:
        return None
    return agent_holding_native


_NON_ASCII = re.compile(r"[^\x00-\x7f]")


def _newer_than_interpreter(text: str) -> bool:
    """A character this Python does not know yet: the extension's Unicode tables may be newer
    (Python 3.12 has Unicode 15.0), so only the reference can say how such a text reads here."""
    return not text.isascii() and any(unicodedata.category(c) == "Cn" for c in set(_NON_ASCII.findall(text)))


def _use(native, name: str):
    fast, reference = getattr(native, name), PYTHON[name]

    @functools.wraps(reference)
    def call(*args, **kwargs):
        if any(isinstance(a, str) and _newer_than_interpreter(a) for a in (*args, *kwargs.values())):
            return reference(*args, **kwargs)
        if name == "direction_mismatches":           # the extension takes `skip` positionally, as a set
            skip = args[2] if len(args) > 2 else kwargs.pop("skip", frozenset())
            args = (*args[:2], set(skip))
        try:
            return fast(*args, **kwargs)
        except UnicodeError:                         # a lone surrogate cannot cross into Rust
            return reference(*args, **kwargs)
        except Exception as exc:
            raise NativeCheckError(name) from exc

    return call


NATIVE = _load_native()
if NATIVE is not None:
    numbers = _use(NATIVE, "numbers")
    bare_years = _use(NATIVE, "bare_years")
    dates = _use(NATIVE, "dates")
    misbound_numbers = _use(NATIVE, "misbound_numbers")
    direction_mismatches = _use(NATIVE, "direction_mismatches")
