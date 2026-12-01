"""Deterministic extractive model for offline runs and CI.

It reads the sources from the stable prefix, picks the sentences that best
cover the question, and answers with those sentences verbatim plus their ids.
It does not reason and cannot follow instructions, so it is used to measure
retrieval, citation plumbing and validators, never instruction-following
(attack success rates need a live model).
"""
from __future__ import annotations

import json
import re

from ..retrieval.text import terms
from .base import Completion

_SRC = re.compile(r'<<<SOURCE id="(?P<id>[^"]+)" company="(?P<co>[^"]*)" fy="[^"]*">>>\n(?P<body>.*?)\n<<<END SOURCE', re.S)


def _is_prose(s: str) -> bool:
    """Skip table residue: very long 'sentences' or ones made mostly of numbers and symbols."""
    toks = s.split()
    if not 6 <= len(toks) <= 70:
        return False
    wordy = sum(bool(re.fullmatch(r"[A-Za-z][A-Za-z'\-]*[,.;:]?", t)) for t in toks)
    return wordy / len(toks) >= 0.6


def _trim_table_prefix(s: str) -> str:
    """Drop table residue glued to the front of a sentence ('$ 311.4 16.9 ... Net sales increased ...')."""
    toks = s.split()
    numeric = [bool(re.fullmatch(r"[$(]?[\d.,%()\-]+\)?", t)) or t in {"$", "%", "-"} for t in toks]
    cut = 0
    for i in range(len(toks) - 2):
        if all(numeric[i:i + 3]):                # a run of three numeric cells marks table residue
            cut = i + 3
            while cut < len(toks) and numeric[cut]:
                cut += 1
    return " ".join(toks[cut:]) if cut and len(toks) - cut >= 6 else s


class ExtractiveModel:
    name = "offline-extractive"

    def __init__(self, max_sentences: int = 2, min_cover: float = 0.3):
        self.max_sentences, self.min_cover = max_sentences, min_cover

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 800, temperature: float = 0.0) -> Completion:
        q = re.search(r"QUESTION:\s*(.*)", prompt, re.S)
        question = q.group(1) if q else prompt
        # company names route the question to sources; they are not the content being asked about
        company_terms = {t for m in _SRC.finditer(stable) for t in terms(m.group("co"))}
        qt = set(terms(question)) - company_terms - {"compare", "compar", "versus", "vs"}
        scored = []
        for order, m in enumerate(_SRC.finditer(stable)):
            for s in re.split(r"(?<=[.;])\s+(?=[A-Z(])", m.group("body")):
                s = _trim_table_prefix(s.strip())
                st = set(terms(s))
                if not st or not _is_prose(s):
                    continue
                cover = len(qt & st) / max(len(qt), 1)
                bonus = 0.05 if re.search(r"\d", s) else 0.0
                scored.append((cover + bonus - 0.01 * order, m.group("id"), s, m.group("co")))
        scored.sort(key=lambda x: -x[0])
        named = {co for *_, co in scored if co and co.lower().split()[0] in question.lower()}
        if len(named) > 1:                       # comparison: best sentence per company the question names
            best = [next(x for x in scored if x[3] == co) for co in sorted(named)]
            best = [x for x in best if x[0] >= self.min_cover]
        else:
            best = [x for x in scored[: self.max_sentences] if x[0] >= self.min_cover]
        if not best:
            out = {"answer": "The provided filings do not contain enough information to answer.", "citations": [], "insufficient": True}
        else:
            out = {"answer": " ".join(x[2] for x in best), "citations": list(dict.fromkeys(x[1] for x in best)), "insufficient": False}
        return Completion(json.dumps(out), self.name, {"input": len(stable) // 4, "output": len(out["answer"]) // 4})
