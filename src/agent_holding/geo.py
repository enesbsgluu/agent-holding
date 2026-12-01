"""GEO / AEO publishing: answer blocks, FAQPage JSON-LD and llms.txt entries.

Answer engines quote short, self-contained, factual blocks and favour pages that
mark them up as structured data. Everything published here comes from an answer
that already passed the compliance checks, and keeps its citations.
"""
from __future__ import annotations

import json
import re

from .types import Answer, Chunk

MIN_WORDS, MAX_WORDS = 40, 60


def answer_block(ans: Answer, chunks: dict[str, Chunk]) -> str:
    """A 40-60 word block: the answer's own sentences, plus a source line naming company and fiscal year."""
    cited = [chunks[c] for c in ans.citations if c in chunks]
    ref = "; ".join(dict.fromkeys(f"{c.company} Form 10-K FY{c.fiscal_year}" for c in cited))
    sents = re.split(r"(?<=[.;])\s+", ans.text.strip())
    words: list[str] = []
    for s in sents:
        w = s.split()
        if len(words) + len(w) > MAX_WORDS - len(ref.split()) - 2 and words:
            break
        words.extend(w)
    words = words[: MAX_WORDS - len(ref.split()) - 2]
    body = " ".join(words).rstrip(",;")
    if not body.endswith("."):
        body += "."
    return f"{body} Source: {ref}." if ref else body


def word_count(text: str) -> int:
    return len(text.split())


def faq_jsonld(pairs: list[tuple[str, str, list[str]]]) -> str:
    """FAQPage structured data; each answer carries the URLs of the filings it cites."""
    doc = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a, **({"citation": urls} if urls else {})}}
            for q, a, urls in pairs
        ],
    }
    return json.dumps(doc, indent=1, ensure_ascii=False)


def llms_txt_entry(question: str, block: str, url: str) -> str:
    return f"- [{question}]({url}): {block}"
