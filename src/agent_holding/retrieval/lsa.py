"""Latent semantic analysis (TF-IDF + truncated SVD) as the offline dense retriever.

This is a classical, deterministic stand-in for neural embeddings so that CI
needs no model download or API key. It is named LSA everywhere on purpose:
it captures co-occurrence structure, not the meaning a neural embedder learns.
A neural embedder plugs in through the same `search` interface.
"""
from __future__ import annotations

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer

from ..types import Chunk
from .text import terms


class LSA:
    name = "lsa"

    def __init__(self, chunks: list[Chunk], dims: int = 256, seed: int = 0):
        self.chunks = chunks
        self.vec = TfidfVectorizer(analyzer=terms, sublinear_tf=True, min_df=2)
        x = self.vec.fit_transform([c.company + " " + c.text for c in chunks])
        dims = min(dims, x.shape[1] - 1, x.shape[0] - 1)
        self.svd = TruncatedSVD(n_components=dims, random_state=seed)
        z = self.svd.fit_transform(x)
        self.z = z / np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-12)

    def search(self, query: str, k: int = 50) -> list[tuple[int, float]]:
        q = self.svd.transform(self.vec.transform([query]))[0]
        q = q / max(np.linalg.norm(q), 1e-12)
        sims = self.z @ q
        idx = np.argsort(-sims, kind="stable")[:k]
        return [(int(i), float(sims[i])) for i in idx]
