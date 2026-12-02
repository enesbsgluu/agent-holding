"""Output contract checks: sections and word range."""
from __future__ import annotations

import json
import re

from . import CheckContext, register


def key(section: str) -> str:
    """'Behaviour and metric per scenario' -> 'behaviour_and_metric_per_scenario'."""
    return re.sub(r"[^0-9a-zçğıöşü]+", "_", section.lower()).strip("_")


def message_sections(text: str, sections) -> dict[str, str]:
    """A labelled message ('Public reply: ...' lines or '## Public reply' headings) split by the card's sections:
    section key -> its text. A section starts only at one of the card's own labels; anything else is its text."""
    # A label is the section name followed by a colon anywhere (labels may share a line: found by the M3 recorded
    # run), or a markdown heading line with the section name. A name without its colon is text.
    alts = []
    for s in sections:
        words = r"[\s_-]+".join(re.escape(w) for w in re.split(r"[\s_-]+", s.strip()) if w)
        alts.append(rf"(?:^|(?<=[\s.;,!?)\]]))\**(?P<k{len(alts)}>{words})\**\s*:"
                    rf"|^[ \t]*#{{1,4}}[ \t]*\**(?P<h{len(alts)}>{words})\**[ \t]*:?[ \t]*$")
    if not alts:
        return {}
    pat = re.compile("|".join(alts), re.I | re.M)
    marks = []
    for m in pat.finditer(text):
        name = next(v for k, v in m.groupdict().items() if v)
        marks.append((key(name), m.start(), m.end()))
    out: dict[str, str] = {}
    for i, (k, _, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(text)
        out[k] = "\n".join(x.strip() for x in text[end:stop].splitlines() if x.strip()).strip()
    return out


@register("shape.sections")
def _sections(text: str, ctx: CheckContext, params: dict) -> list[str]:
    fmt = ctx.output_format
    if fmt in ("json", "card"):
        try:
            d = json.loads(text)
        except ValueError:
            return ["not-json"]
        if not isinstance(d, dict):
            return ["not-json-object"]
        want = [key(s) for s in ctx.sections]
        got = [key(str(k)) for k in d]                    # 'Verdict' and 'verdict' name the same section
        out = [f"missing-field:{k}" for k in want if k not in got]
        out += [f"unexpected-field:{k}" for k in got if k not in want]
        return out
    if fmt == "markdown":
        heads = {key(m.group(1)) for m in re.finditer(r"^#{1,4}\s+(.+?)\s*#*\s*$", text, re.M)}
        return [f"missing-section:{s}" for s in ctx.sections if key(s) not in heads]
    if fmt == "message":
        if not text.strip():
            return ["empty-message"]
        if not (params.get("labelled") and ctx.sections):
            return []
        got = message_sections(text, ctx.sections)
        out = [f"missing-section:{s}" for s in ctx.sections if key(s) not in got]
        return out + [f"empty-section:{s}" for s in ctx.sections if key(s) in got and not got[key(s)]]
    return [f"unknown-format:{fmt}"]


@register("shape.word-range")
def _words(text: str, ctx: CheckContext, params: dict) -> list[str]:
    n = len(text.split())
    lo, hi = int(params.get("min", 0)), int(params.get("max", 10 ** 9))
    return [] if lo <= n <= hi else [f"word-count:{n} not in {lo}-{hi}"]
