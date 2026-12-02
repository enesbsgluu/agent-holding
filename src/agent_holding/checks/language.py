"""Language match: reply in the language of the latest inbound message.

A small detector for the two languages the holding works in. It counts function words and
Turkish letters; a text with too little evidence (an emoji, "ok", a number) is neutral and is
not judged, as the holding's language rule says.
"""
from __future__ import annotations

import re

from . import CheckContext, register
from .phrases import tr_lower

_TR = {"ve", "bir", "bu", "için", "ile", "da", "de", "çok", "daha", "olarak", "gibi", "mı", "mi", "ne", "değil", "var",
       "yok", "en", "her", "size", "sizin", "biz", "bizim", "ama", "veya", "hemen", "nasıl", "merhaba", "teşekkürler"}
_EN = {"the", "and", "of", "to", "is", "for", "with", "a", "in", "on", "that", "this", "are", "you", "your", "we", "our",
       "us", "let", "will", "be", "it", "hello", "thanks", "back", "get"}
_TR_LETTERS = re.compile(r"[çğışöü]")


def detect_language(text: str, min_evidence: int = 2) -> str | None:
    words = re.findall(r"[^\W\d_]+", tr_lower(text))
    tr = sum(w in _TR for w in words) + 2 * sum(bool(_TR_LETTERS.search(w)) for w in words)
    en = sum(w in _EN for w in words)
    if max(tr, en) < min_evidence or tr == en:
        return None
    return "tr" if tr > en else "en"


@register("lang.match")
def _match(text: str, ctx: CheckContext, params: dict) -> list[str]:
    if not ctx.language:
        return []
    got = detect_language(text)
    return [f"language:{got}!={ctx.language}"] if got and got != ctx.language else []
