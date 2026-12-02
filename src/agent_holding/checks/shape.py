"""Output contract checks: sections and word range."""
from __future__ import annotations

import json
import re

from . import CheckContext, register


def key(section: str) -> str:
    """'Behaviour and metric per scenario' -> 'behaviour_and_metric_per_scenario'."""
    return re.sub(r"[^0-9a-zçğıöşü]+", "_", section.lower()).strip("_")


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
        return [] if text.strip() else ["empty-message"]
    return [f"unknown-format:{fmt}"]


@register("shape.word-range")
def _words(text: str, ctx: CheckContext, params: dict) -> list[str]:
    n = len(text.split())
    lo, hi = int(params.get("min", 0)), int(params.get("max", 10 ** 9))
    return [] if lo <= n <= hi else [f"word-count:{n} not in {lo}-{hi}"]
