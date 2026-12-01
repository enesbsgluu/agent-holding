"""Hybrid retrieval: BM25 + LSA fused with reciprocal rank fusion, then optional rerank."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..types import Chunk, Hit
from .bm25 import BM25
from .lsa import LSA
from .rerank import FeatureReranker


@dataclass(frozen=True)
class RetrievalConfig:
    mode: str = "hybrid"          # "bm25" | "lsa" | "hybrid"
    rrf_k: int = 60
    w_bm25: float = 1.0
    w_lsa: float = 1.0
    candidates: int = 50
    rerank: bool = True
    lsa_dims: int = 256


def rrf_fuse(rankings: dict[str, list[int]], k: int = 60, weights: dict[str, float] | None = None) -> list[tuple[int, float, dict[str, int]]]:
    """Reciprocal rank fusion: score(d) = sum_r w_r / (k + rank_r(d)), ranks start at 1."""
    weights = weights or {}
    scores: dict[int, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    for name, ids in rankings.items():
        w = weights.get(name, 1.0)
        for r, i in enumerate(ids, start=1):
            scores[i] = scores.get(i, 0.0) + w / (k + r)
            ranks.setdefault(i, {})[name] = r
    order = sorted(scores, key=lambda i: (-scores[i], i))
    return [(i, scores[i], ranks[i]) for i in order]


class HybridRetriever:
    def __init__(self, chunks: list[Chunk], cfg: RetrievalConfig = RetrievalConfig()):
        self.chunks, self.cfg = chunks, cfg
        self.bm25 = BM25(chunks) if cfg.mode in ("bm25", "hybrid") else None
        self.lsa = LSA(chunks, dims=cfg.lsa_dims) if cfg.mode in ("lsa", "hybrid") else None
        self.reranker = FeatureReranker() if cfg.rerank else None

    def with_config(self, cfg: RetrievalConfig) -> "HybridRetriever":
        """A retriever with different fusion/rerank settings that reuses the built indexes."""
        other = object.__new__(HybridRetriever)
        other.chunks, other.cfg = self.chunks, cfg
        other.bm25 = self.bm25 if cfg.mode in ("bm25", "hybrid") else None
        other.lsa = self.lsa if cfg.mode in ("lsa", "hybrid") else None
        if (cfg.mode in ("bm25", "hybrid") and other.bm25 is None) or (cfg.mode in ("lsa", "hybrid") and other.lsa is None) \
                or (other.lsa is not None and cfg.lsa_dims != self.cfg.lsa_dims):
            raise ValueError("indexes for this config were not built")
        other.reranker = FeatureReranker() if cfg.rerank else None
        return other

    def search(self, query: str, k: int = 5) -> list[Hit]:
        c = self.cfg
        engines = [e for e in (self.bm25, self.lsa) if e is not None]
        # the two first-stage retrievers are independent: run them in parallel
        with ThreadPoolExecutor(max_workers=len(engines)) as pool:
            results = list(pool.map(lambda e: (e.name, e.search(query, c.candidates)), engines))
        rankings = {name: [i for i, _ in res] for name, res in results}
        fused = rrf_fuse(rankings, c.rrf_k, {"bm25": c.w_bm25, "lsa": c.w_lsa})[: c.candidates]
        hits = [Hit(self.chunks[i], s, r) for i, s, r in fused]
        if self.reranker:
            hits = self.reranker.rerank(query, hits)
        return hits[:k]
