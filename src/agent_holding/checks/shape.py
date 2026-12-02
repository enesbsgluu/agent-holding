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
    names = {key(s) for s in sections}
    label = re.compile(r"^\s*(?:#{1,4}\s*)?\**([^:\n*#]+?)\**\s*(?::|$)(.*)$")
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        m = label.match(line)
        if m and key(m.group(1)) in names:
            cur = key(m.group(1))
            out[cur] = [m.group(2).strip()]
        elif cur is not None:
            out[cur].append(line.strip())
    return {k: "\n".join(x for x in v if x).strip() for k, v in out.items()}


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
