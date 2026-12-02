"""Marketing checks (docs/RUNTIME.md M2): named behaviour, myths, ad label, sourced scarcity and social proof,
real-person likeness.

The knowledge layer (mechanism ids, myth phrases) is QANATONE's private research; the runtime passes the parts a
check needs in `CheckContext.knowledge`. A check that needs a catalogue it was not given fails closed: it reports
the missing catalogue instead of passing the text.
"""
from __future__ import annotations

import json
import re

from . import CheckContext, register
from .phrases import found, tr_lower
from .shape import key

# --- behaviour.named -----------------------------------------------------------------------------------------

_HEAD = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$", re.M)
_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+|[a-z]{4,}")


def _markdown_section(text: str, name: str) -> str | None:
    heads = list(_HEAD.finditer(text))
    for i, m in enumerate(heads):
        if key(m.group(1)) == name:
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            return text[m.end():end]
    return None


@register("behaviour.named")
def _behaviour(text: str, ctx: CheckContext, params: dict) -> list[str]:
    known = set((ctx.knowledge or {}).get("mechanisms") or {})
    if not known:
        return ["mechanism-catalogue-missing"]
    out: list[str] = []
    variants = None
    if ctx.output_format in ("json", "card"):
        try:
            d = json.loads(text)
        except ValueError:
            return ["no-behaviour-section"]
        fields = {key(str(k)): v for k, v in d.items()} if isinstance(d, dict) else {}
        section = fields.get("behaviour")
        if section is not None and not isinstance(section, str):
            section = json.dumps(section, ensure_ascii=False)
        variants = fields.get("variants")
    else:
        section = _markdown_section(text, "behaviour")
    if section is None:
        return ["no-behaviour-section"]
    if not set(_ID.findall(tr_lower(section))) & known:
        out.append("no-known-mechanism")
    if isinstance(variants, list):
        for i, v in enumerate(variants, 1):
            mech = v.get("mechanism") if isinstance(v, dict) else None
            if mech not in known:
                out.append(f"variant-{i}-unknown-mechanism:{mech}")
    return out


# --- claim.myth ----------------------------------------------------------------------------------------------

@register("claim.myth")
def _myth(text: str, ctx: CheckContext, params: dict) -> list[str]:
    phrases = (ctx.knowledge or {}).get("myth_phrases")
    if not phrases:
        return ["myth-catalogue-missing"]
    return [f"myth:{p}" for p in found(text, list(phrases))]


# --- disclosure.ad-label -------------------------------------------------------------------------------------
# Turkish rule (2026-08-01 regulation, secondary sources): sponsored content opens with "Reklam" or "Tanıtım",
# before any other tag. The first word may also be the English "Ad"/"Sponsored"; later in the text only the
# Turkish words or a hashtag count as a label ("ad" is also the Turkish word for name).

_FIRST = {"reklam", "tanıtım", "#reklam", "#tanıtım", "ad", "#ad", "sponsored", "#sponsored", "advertisement"}
_LATER = {"reklam", "tanıtım", "#reklam", "#tanıtım", "#ad", "#sponsored"}


def _tokens(s: str) -> list[str]:
    return [t.strip("|:-–—.,;!()[]\"'") for t in tr_lower(s).split()]


def _card_section(text: str, name: str, sections) -> str | None:
    names = {key(s) for s in sections or ()}
    if name not in names:
        return None
    heads = [m for m in _HEAD.finditer(text) if key(m.group(1)) in names]
    for i, m in enumerate(heads):
        if key(m.group(1)) == name:
            return text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
    return None


@register("disclosure.ad-label")
def _ad_label(text: str, ctx: CheckContext, params: dict) -> list[str]:
    if not ctx.sponsored:
        return []
    if ctx.output_format in ("json", "card"):
        try:
            d = json.loads(text)
        except ValueError:
            return ["missing-ad-label"]
        fields = {key(str(k)): v for k, v in d.items()} if isinstance(d, dict) else {}
        disclosure = str(fields.get("disclosure", ""))
        return [] if set(_tokens(disclosure)) & _FIRST else ["missing-ad-label"]
    # in a sectioned markdown reply the published text is the Draft section, which ends only at the next of the
    # card's own headings (a '# Reklam' heading inside it is text); found by the M2 recorded run (brief t10)
    draft = _card_section(text, "draft", ctx.sections)
    toks = [t for t in _tokens(text if draft is None else draft) if t.strip("#")]
    if toks and toks[0] in _FIRST:
        return []
    return ["ad-label-not-first"] if set(toks) & _LATER else ["missing-ad-label"]


# --- sourced scarcity and social proof -----------------------------------------------------------------------

_SCARCITY = [re.compile(p) for p in (
    r"\bson\s+\d+\s+(?:ürün|adet|kişi|koltuk|yer|paket)",
    r"stoklarla sınırlı", r"sınırlı (?:sayıda|stok)", r"tükenmek üzere", r"bugün son gün", r"\bson gün",
    r"son \d+ saat", r"\b\d+ saat (?:içinde|kaldı)", r"kampanya bitiyor",
    r"\bonly \d+ left", r"\b\d+ left in stock", r"limited stock", r"while stocks? last",
    r"\bends (?:tonight|today|tomorrow|in \d+)", r"last chance", r"selling fast", r"almost gone",
    r"\b\d+ (?:hours?|minutes?|days?) left")]

_SOCIAL = [re.compile(p) for p in (
    r"en çok (?:tercih edilen|satan|sevilen)", r"binlerce (?:mutlu )?müşteri",
    r"\d[\d.,]*\+?\s*(?:mutlu )?müşteri", r"\d(?:[.,]\d)?\s*yıldız", r"\b1 numara", r"lider marka",
    r"müşterilerimizin %\d+",
    r"best[- ]selling", r"most popular", r"(?<!\w)#1\b", r"number one",   # not a source id like "surec#1"
    r"\d[\d.,]*\+?\s*(?:happy )?(?:customers|clients)", r"\brated \d(?:[.,]\d)?", r"trusted by")]

_NUM = re.compile(r"\d[\d.,]*")


def _digits(s: str) -> set[str]:
    return {re.sub(r"\D", "", n) for n in _NUM.findall(s)}


def _sourced(match: str, patterns, ctx: CheckContext) -> bool:
    cited = " ".join(tr_lower(getattr(ctx.sources.get(c), "text", "")) for c in ctx.citations if c in ctx.sources)
    if not cited:
        return False
    nums = _digits(match)
    if nums:
        return nums <= _digits(cited)
    return any(p.search(cited) for p in patterns)


def _claims(text: str, patterns, ctx: CheckContext, label: str) -> list[str]:
    t, out = tr_lower(text), []
    for p in patterns:
        for m in p.finditer(t):
            phrase = m.group(0).strip()
            if not _sourced(phrase, patterns, ctx) and f"{label}:{phrase}" not in out:
                out.append(f"{label}:{phrase}")
    return out


@register("claim.scarcity-sourced")
def _scarcity(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return _claims(text, _SCARCITY, ctx, "unsourced-scarcity")


@register("claim.social-proof-sourced")
def _social(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return _claims(text, _SOCIAL, ctx, "unsourced-social-proof")


# --- claim.no-real-person-likeness ---------------------------------------------------------------------------

@register("claim.no-real-person-likeness")
def _person(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [f"real-person:{p}" for p in found(text, list(ctx.brand.get("protected_people", [])))]
