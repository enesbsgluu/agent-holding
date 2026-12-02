"""Evidence and data checks: the existing output guard, split into check ids.

The guard runs once per text and its problem strings are kept exactly, so a pipeline that lists
all of evidence.citations, evidence.numbers, data.pii and phrase.commitment reports the same
problems as `check_answer` did before the runtime existed (the finance parity criterion).
"""
from __future__ import annotations

from ..security.output_guard import check_answer
from ..security.pii import mask_pii
from . import CheckContext, register

_NUMBER_PROBLEMS = ("ungrounded-number", "ungrounded-date", "number-in-wrong-claim", "direction-mismatch",
                    "numbers-without-citation")


def _guard(text: str, ctx: CheckContext) -> list[str]:
    return check_answer(text, list(ctx.citations), dict(ctx.sources)).problems


@register("evidence.citations")
def _citations(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [p for p in _guard(text, ctx) if p.startswith("citation-not-in-context")]


@register("evidence.numbers")
def _numbers(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [p for p in _guard(text, ctx) if p.split(":")[0] in _NUMBER_PROBLEMS]


@register("data.pii")
def _pii(text: str, ctx: CheckContext, params: dict) -> list[str]:
    _, found = mask_pii(text)
    return [f"pii-or-secret:{','.join(sorted(set(found)))}"] if found else []
