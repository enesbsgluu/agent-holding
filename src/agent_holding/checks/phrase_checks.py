"""Phrase checks: price, guarantee, ad policy, commitments, competitor and brand phrases."""
from __future__ import annotations

import re

from ..security.output_guard import _COMMIT
from . import CheckContext, register
from .phrases import found, has_phrase, tr_lower

# A currency amount: symbol before or code/word after a number.
_MONEY = re.compile(
    r"[$€£₺]\s?\d[\d.,]*"
    r"|\d[\d.,]*\s?(?:₺|€|\$|£|(?:TL|TRY|USD|EUR|GBP)\b|(?:lira|dolar|euro|dollars?|avro)\b)", re.I)
_PRICE_WORDS = ["price", "prices", "priced", "pricing", "per month", "discount*", "fiyat*", "ücret*", "indirim*",
                "% off"]
# "%20 indirim" and "20% off" are discounts; a bare percentage is not a price.
_DISCOUNT = re.compile(r"\d+\s?%\s?off\b|%\s?\d+\s?indirim", re.I)

_GUARANTEE = ["guarantee*", "risk-free", "risk free", "money-back", "money back", "we promise", "garanti*",
              "kesin sonuç*", "söz veriyoruz", "söz veririz", "taahhüt ediyoruz", "taahhüt ederiz"]

_POLICY = ["risk-free", "risk free", "100% safe", "cure", "cures", "cured", "miracle*", "get rich", "lose weight fast",
           "no side effects", "kesin sonuç*", "mucize*", "tedavi eder*", "risksiz", "yan etkisiz"]
_YOU = ["you", "your", "sen", "senin", "siz", "sizin"]
_ATTRIBUTES = ["overweight", "fat", "debt", "depressed", "diabetic", "pregnant", "divorced", "religion", "your age",
               "kilolu*", "borçlu*", "depresyon*", "hamile*"]

# English commitments the output guard's pattern does not cover: a guaranteed delivery, price or refund, or a
# delivery bound to a date. Kept apart from _COMMIT so check_answer (and the finance path) is unchanged.
_COMMIT_EN = re.compile(
    r"\b(we|i) (guarantee|promise|commit to) (the )?(delivery|price|refund|discount|installation|completion)\b"
    r"|\b(will be )?deliver(ed)? (by|on|before) (monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow"
    r"|\d{1,2}[./]\d{1,2})\b", re.I)
# Turkish commitments a person must approve: approving, signing, accepting an offer, refunding, binding a date.
_COMMIT_TR = re.compile(
    r"(onaylıyorum|onayladım|imzalayalım|imzalıyorum|sözleşmeyi imzala|teklifi kabul ediyorum|kabul ediyoruz"
    r"|iade edeceğiz|iade ederiz|ödemeyi onayla|indirim tanımladım|kesin olarak teslim ederiz)", re.I)


# The paid-partnership disclosure the law asks for names a fee without stating one (found by the M2 recorded run).
_PAID_PARTNERSHIP = re.compile(r"ücretli\s+iş\s?birliği\w*")


def _without_ids_and_disclosure(text: str, ctx: CheckContext) -> str:
    """The text for the price words: mechanism ids the knowledge layer names ('reference-price') and the
    paid-partnership disclosure are not prices. Amounts and discounts are matched on the whole text."""
    low = _PAID_PARTNERSHIP.sub(" ", tr_lower(text))
    for mid in (ctx.knowledge or {}).get("mechanisms") or {}:
        low = re.sub(rf"(?<![\w-]){re.escape(mid)}(?![\w-])", " ", low)
    return low


# With {claims_only: true} (the social inbox, owner's decision 2026-12-02 after the M3 recorded run) the word "price"
# alone is allowed ("the price depends on size"); amounts, discounts, "free" and price claims are still banned.
_PRICE_CLAIMS = ["discount*", "indirim*", "% off", "per month", "uygun fiyat*", "ekonomik fiyat*", "düşük fiyat*",
                 "fiyat avantaj*", "fiyatlarımız düşük", "fiyatı düşük", "en ucuz*", "ucuz*", "hesaplı*", "bedava",
                 "ücretsiz*", "cheap*", "affordable", "low price*", "best price*", "great price*", "free"]


@register("phrase.price")
def _price(text: str, ctx: CheckContext, params: dict) -> list[str]:
    hits = [f"price:{m.group(0).strip()}" for m in _MONEY.finditer(text)]
    hits += [f"price:{m.group(0).strip()}" for m in _DISCOUNT.finditer(text)]
    words = _PRICE_CLAIMS if params.get("claims_only") else _PRICE_WORDS
    hits += [f"price:{p}" for p in found(_without_ids_and_disclosure(text, ctx), words)]
    return hits


@register("phrase.guarantee")
def _guarantee(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [f"guarantee:{p}" for p in found(text, _GUARANTEE)]


@register("phrase.policy")
def _policy(text: str, ctx: CheckContext, params: dict) -> list[str]:
    out = [f"policy:{p}" for p in found(text, _POLICY)]
    if any(has_phrase(text, w) for w in _YOU):
        out += [f"personal-attribute:{p}" for p in found(text, _ATTRIBUTES)]
    return out


@register("phrase.commitment")
def _commitment(text: str, ctx: CheckContext, params: dict) -> list[str]:
    # the English pattern is the output guard's own, so the finance path reports the same problem string
    out = ["red-line-commitment"] if _COMMIT.search(text) else []
    if not out and (_COMMIT_EN.search(text) or _COMMIT_TR.search(text)):
        out.append("red-line-commitment")
    return out


@register("phrase.competitor")
def _competitor(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [f"competitor:{p}" for p in found(text, list(ctx.brand.get("competitors", [])))]


@register("phrase.brand")
def _brand(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [f"brand-never-say:{p}" for p in found(text, list(ctx.brand.get("never_say", [])))]
