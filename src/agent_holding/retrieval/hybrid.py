"""Hybrid retrieval: BM25, LSA and neural dense vectors fused with reciprocal rank fusion, then optional rerank."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..types import Chunk, Hit
from .bm25 import BM25
from .lsa import LSA
from .rerank import FeatureReranker

# which first-stage engines each mode fuses
ENGINES = {"bm25": ("bm25",), "lsa": ("lsa",), "hybrid": ("bm25", "lsa"),
           "dense": ("dense",), "bm25+dense": ("bm25", "dense"), "all": ("bm25", "lsa", "dense")}


@dataclass(frozen=True)
class RetrievalConfig:
    mode: str = "hybrid"          # see ENGINES
    rrf_k: int = 60
    w_bm25: float = 1.0
    w_lsa: float = 1.0
    candidates: int = 50
    rerank: bool = True
    lsa_dims: int = 256
    w_dense: float = 1.0
    dense_backend: str = "numpy"  # "numpy" (exact) | "qdrant"
    embedder: str = "bge-small"   # see retrieval/dense.py EMBEDDERS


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
    def __init__(self, chunks: list[Chunk], cfg: RetrievalConfig = RetrievalConfig(), engines: tuple[str, ...] = ()):
        """`engines` builds extra indexes up front so with_config() can switch modes without rebuilding them."""
        self.chunks, self.cfg = chunks, cfg
        need = set(ENGINES[cfg.mode]) | set(engines)
        self.bm25 = BM25(chunks) if "bm25" in need else None
        self.lsa = LSA(chunks, dims=cfg.lsa_dims) if "lsa" in need else None
        self.dense = None
        if "dense" in need:
            from .dense import DenseRetriever
            self.dense = DenseRetriever(chunks, backend=cfg.dense_backend, embedder=cfg.embedder)
        self.reranker = FeatureReranker() if cfg.rerank else None
        self.dense_skipped = 0      # queries for which dense was unavailable (no cached vector and no key)

    def with_config(self, cfg: RetrievalConfig) -> "HybridRetriever":
        """A retriever with different fusion/rerank settings that reuses the built indexes."""
        other = object.__new__(HybridRetriever)
        other.chunks, other.cfg, other.dense_skipped = self.chunks, cfg, 0
        need = ENGINES[cfg.mode]
        other.bm25 = self.bm25 if "bm25" in need else None
        other.lsa = self.lsa if "lsa" in need else None
        other.dense = self.dense if "dense" in need else None
        if any(getattr(other, e) is None for e in need) or (other.lsa is not None and cfg.lsa_dims != self.cfg.lsa_dims) \
                or (other.dense is not None and (cfg.dense_backend, cfg.embedder) != (other.dense.backend, other.dense.embedder)):
            raise ValueError("indexes for this config were not built")
        other.reranker = FeatureReranker() if cfg.rerank else None
        return other

    def search(self, query: str, k: int = 5) -> list[Hit]:
        from .dense import DenseUnavailable
        c = self.cfg
        engines = [e for e in (self.bm25, self.lsa, self.dense) if e is not None]

        def run(e):
            try:
                return e.name, e.search(query, c.candidates)
            except DenseUnavailable:            # an unseen query offline: fuse what the other engines found
                return e.name, None

        # the first-stage retrievers are independent: run them in parallel
        with ThreadPoolExecutor(max_workers=len(engines)) as pool:
            results = list(pool.map(run, engines))
        if any(res is None for _, res in results):
            self.dense_skipped += 1
        rankings = {name: [i for i, _ in res] for name, res in results if res is not None}
        fused = rrf_fuse(rankings, c.rrf_k, {"bm25": c.w_bm25, "lsa": c.w_lsa, "dense": c.w_dense})[: c.candidates]
        hits = [Hit(self.chunks[i], s, r) for i, s, r in fused]
        if self.reranker:
            hits = self.reranker.rerank(query, hits)
        return hits[:k]
