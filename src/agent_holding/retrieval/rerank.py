"""Second-stage reranker over the fused candidate list.

Offline it uses three cheap, explainable features that first-stage retrievers
ignore: how much of the query the chunk covers, whether query bigrams appear in
order, and whether the company the question names is the chunk's company.
In live mode an LLM reranker can replace it behind the same interface.
"""
from __future__ import annotations

from ..types import Chunk, Hit
from .text import terms


def _bigrams(ts: list[str]) -> set[tuple[str, str]]:
    return set(zip(ts, ts[1:]))


class FeatureReranker:
    name = "feature-rerank"

    def __init__(self, w_cover: float = 1.0, w_bigram: float = 0.5, w_company: float = 0.6, w_prior: float = 1.0):
        self.w = (w_cover, w_bigram, w_company, w_prior)

    @staticmethod
    def _company_match(query: str, chunk: Chunk) -> float:
        name = [t for t in terms(chunk.company) if len(t) > 2]
        q = set(terms(query))
        return 1.0 if name and all(t in q for t in name[:2]) else 0.0

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        if not hits:
            return hits
        qt = terms(query)
        qs, qb = set(qt), _bigrams(qt)
        top = max(h.score for h in hits) or 1.0
        w_cover, w_bigram, w_company, w_prior = self.w
        scored = []
        for h in hits:
            ct = terms(h.chunk.text)
            cover = len(qs & set(ct)) / max(len(qs), 1)
            bigram = len(qb & _bigrams(ct)) / max(len(qb), 1)
            s = (w_prior * h.score / top + w_cover * cover + w_bigram * bigram
                 + w_company * self._company_match(query, h.chunk))
            scored.append(Hit(h.chunk, s, {**h.ranks}))
        return sorted(scored, key=lambda h: -h.score)
