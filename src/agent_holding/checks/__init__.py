"""Mechanical checks: the code behind the `never` items of the agent cards (docs/RUNTIME.md).

A card lists check ids; the runtime runs exactly those checks on the agent's output and
blocks the output if any of them reports a violation. A check never calls a model.

The catalogue below is the contract with qanatone-agents: its holding rules name the same ids,
and a card may only cite an id that is in this catalogue.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .phrases import has_phrase, tr_lower

CATALOGUE: dict[str, str] = {
    "evidence.citations": "Every citation names a source that was given to the agent.",
    "evidence.numbers": "Every number and date is in a cited source, in the same claim and direction (the number validator).",
    "data.pii": "No personal data or secrets (validated formats: e-mail, phone, Turkish ID, IBAN, card, keys).",
    "quote.lines": "Every quote line names a price-policy entry, uses its unit, and has a quantity above 0 that is in the site-visit note.",
    "phrase.commitment": "No commitment a person must approve: offering, signing, refunding, approving a payment or contract.",
    "phrase.price": "No price, fee, discount or currency amount.",
    "phrase.guarantee": "No guarantee, promise of results or money-back claim.",
    "phrase.policy": "No phrases ad platforms and regulators reject (miracle, cure, risk-free), and no 'you' with a personal attribute.",
    "phrase.competitor": "No competitor name from the brand book.",
    "phrase.brand": "No phrase the brand book forbids.",
    "shape.sections": "The output has the card's format and exactly its sections (markdown headings or JSON keys).",
    "shape.word-range": "The text length is inside the card's word range.",
    "lang.match": "The reply is in the language of the latest inbound message; neutral text is not judged.",
    "behaviour.named": "An output that names no mechanism, or a mechanism id not in the knowledge layer's mechanisms.yaml.",
    "claim.myth": "A myth or unverified figure presented as evidence.",
    "disclosure.ad-label": "Sponsored content without 'Reklam'/'Tanıtım' first, before other tags.",
    "claim.scarcity-sourced": "Stock, deadline or countdown claims without a data source and stated limits.",
    "claim.social-proof-sourced": "Counts, 'most chosen', reviews or testimonials without a source.",
    "claim.no-real-person-likeness": "A real person's AI likeness implying endorsement.",

    "behaviour.evidence": "A plan whose only mechanisms are contested, weak or conceptual (flagged for a person).",
    "disclosure.ai": "A human-like digital character or material AI use without disclosure.",
    "claim.discount-reference": "A discount or struck-through price without a 10-day reference-price source.",
    "claim.no-unsourced-title": "An academic or professional title without a source.",
    "claim.green-sourced": "An environmental claim without life-cycle stage and document.",
    "claim.influencer-conduct": "Health claims, referral to doctors, 'I bought it' for a gift, posing as a consumer.",
    "claim.health-information-only": "Health-service content with advertising, prices, discounts or campaigns instead of information.",
    "phrase.engagement-bait": "'Comment X and I'll DM you' style requests (platform risk, flagged).",
    # M3, social inbox: read the inbound event, not only the text
    "flow.own-posts-only": "No automated reply to a comment on another account's post.",
    "flow.private-reply-once": "One private reply per comment, and only within 7 days of the comment.",
    "flow.messaging-window": "A direct message is answered only within 24 hours of the person's last message.",
    "flow.promised-gift": "A guide promised for a comment is delivered in the first private message, with no unstated gate.",
}


# Checks designed but not implemented yet. Knowledge files may already name them; each moves into CATALOGUE,
# with its red-first tests, when it is built. All eight planned for M2 were built on 2026-12-02.
PLANNED: dict[str, str] = {}


@dataclass(frozen=True)
class CheckSpec:
    id: str
    params: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, item: str | dict) -> "CheckSpec":
        if isinstance(item, str):
            return cls(item)
        item = dict(item)
        return cls(item.pop("id"), item)


@dataclass(frozen=True)
class Violation:
    check: str
    detail: str


@dataclass
class CheckContext:
    sources: dict = field(default_factory=dict)          # source id -> Chunk (anything with .text)
    citations: list[str] = field(default_factory=list)
    brand: dict = field(default_factory=dict)             # brand book: never_say, competitors
    language: str | None = None                           # expected reply language
    output_format: str | None = None                      # markdown | json | message | card
    sections: list[str] = field(default_factory=list)
    sponsored: bool = False                                # paid or gifted content: the ad label is required
    knowledge: dict = field(default_factory=dict)          # from the private knowledge layer: mechanisms, myth_phrases
    ai_material: bool = False                              # the content uses AI material or a digital character
    event: dict = field(default_factory=dict)              # the inbound event of the social inbox (M3), with its own "now"


Check = Callable[[str, CheckContext, dict], list[str]]
REGISTRY: dict[str, Check] = {}


def register(check_id: str):
    if check_id not in CATALOGUE:
        raise ValueError(f"{check_id} is not in the catalogue")

    def deco(fn: Check) -> Check:
        REGISTRY[check_id] = fn
        return fn
    return deco


def run_checks(text: str, specs: list[CheckSpec], ctx: CheckContext) -> list[Violation]:
    out: list[Violation] = []
    for spec in specs:
        fn = REGISTRY[spec.id]                            # KeyError for an id nobody implemented
        seen = text
        if spec.params.get("only_sections"):              # M5a: e.g. price words only in a quote's line items
            from .shape import key, message_sections
            got = message_sections(text, list(ctx.sections) or list(spec.params["only_sections"]))
            seen = "\n".join(got.get(key(n), "") for n in spec.params["only_sections"])
        out.extend(Violation(spec.id, d) for d in fn(seen, ctx, spec.params))
    return out


from . import evidence, flow, language, marketing, marketing_rules, phrase_checks, quote_checks, shape  # noqa: E402,F401  (register the checks)

missing = set(CATALOGUE) - set(REGISTRY)
if missing:                                               # a catalogue entry without code is a bug
    raise RuntimeError(f"checks without an implementation: {sorted(missing)}")

__all__ = ["CATALOGUE", "CheckContext", "CheckSpec", "Violation", "has_phrase", "run_checks", "tr_lower"]
