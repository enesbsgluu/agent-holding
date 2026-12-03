"""Neural dense retrieval: embeddings searched exactly in numpy, or through a Qdrant vector database.

Two embedders, each with its own vector cache committed under data/embeddings/:
  * "bge-small" : BAAI/bge-small-en-v1.5 (384 dims), open weights, runs on CPU through fastembed (ONNX).
  * "gemini"    : gemini-embedding-2 (768 dims) through the Gemini API, document and query task types.
Chunk and query vectors come from the cache (scripts/build_embeddings.py), so offline runs and CI are
deterministic and need neither a model download nor a key. A query that is not cached is embedded live
(fastembed installed, or GEMINI_API_KEY set); otherwise DenseUnavailable is raised and the hybrid
retriever continues with its other engines.

Backends:
  * "numpy"  : exact cosine over the normalised matrix. The reference.
  * "qdrant" : the same vectors in a Qdrant collection, local in-process mode by default, a server when
               QDRANT_URL is set. Payload carries company and fiscal year, so a retrieval sub-agent can
               restrict a search to one company inside the database instead of after it.
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..types import Chunk

CACHE_ROOT = Path(__file__).resolve().parents[3] / "data" / "embeddings"


@dataclass(frozen=True)
class Embedder:
    name: str
    model: str
    dims: int
    kind: str            # "local" (fastembed) | "gemini"


EMBEDDERS = {
    "bge-small": Embedder("bge-small", "BAAI/bge-small-en-v1.5", 384, "local"),
    "gemini": Embedder("gemini", "gemini-embedding-2", 768, "gemini"),
}


class DenseUnavailable(RuntimeError):
    """No cached vector and no way to compute one."""


def cache_dir(embedder: str = "bge-small") -> Path:
    e = EMBEDDERS[embedder]
    return CACHE_ROOT / f"{e.model.split('/')[-1]}-{e.dims}"


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _load(embedder: str, name: str) -> dict[str, np.ndarray]:
    d = cache_dir(embedder)
    meta, mat = d / f"{name}.json", d / f"{name}.npy"
    if not meta.exists():
        return {}
    keys = json.loads(meta.read_text(encoding="utf-8"))["keys"]
    vecs = np.load(mat).astype(np.float32)
    return dict(zip(keys, vecs))


def _normalise(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)


_LOCAL_MODELS: dict[str, object] = {}


def _local(model: str):
    if os.environ.get("HOLDING_LOCAL_EMBED") == "0":       # e.g. a 512 MB host: skip the model, fuse the other engines
        raise DenseUnavailable("live local embedding is switched off (HOLDING_LOCAL_EMBED=0)")
    if model not in _LOCAL_MODELS:
        try:
            from fastembed import TextEmbedding
        except ImportError as e:
            raise DenseUnavailable("query not in the embedding cache and fastembed is not installed") from e
        _LOCAL_MODELS[model] = TextEmbedding(model, **_session_options())
    return _LOCAL_MODELS[model]


def _session_options() -> dict:
    """HOLDING_EMBED_LEAN=1, for a small host: one ONNX thread and no memory arena. The vectors are the
    same; a host that shows many cores but gives a fraction of one otherwise reserves memory per thread."""
    if os.environ.get("HOLDING_EMBED_LEAN") == "1":
        return {"threads": 1, "enable_cpu_mem_arena": False}
    return {}


def warm_up(embedder: str = "bge-small") -> bool:
    """Load the local model now, so that a host too small for it fails at start-up, not on a visitor."""
    try:
        embed(embedder, ["warm up"], "query")
    except DenseUnavailable:
        return False
    return True


def embed(embedder: str, texts: list[str], role: str) -> np.ndarray:
    """Embed live. role is "document" or "query" (bge adds its query instruction, Gemini uses task types)."""
    e = EMBEDDERS[embedder]
    if e.kind == "local":
        m = _local(e.model)
        # small ONNX batches: a batch of 256 long passages stalled on memory on the development machine
        it = m.query_embed(texts, batch_size=16) if role == "query" else m.passage_embed(texts, batch_size=16)
        return _normalise(np.array(list(it), dtype=np.float32))
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise DenseUnavailable("query not in the embedding cache and GEMINI_API_KEY is not set")
    task = "RETRIEVAL_QUERY" if role == "query" else "RETRIEVAL_DOCUMENT"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{e.model}:batchEmbedContents"
    body = {"requests": [{"model": f"models/{e.model}", "content": {"parts": [{"text": t}]},
                          "taskType": task, "outputDimensionality": e.dims} for t in texts]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            v = np.array([x["values"] for x in json.loads(r.read())["embeddings"]], dtype=np.float32)
    except urllib.error.URLError as err:
        raise DenseUnavailable(f"embedding call failed: {err}") from err
    return _normalise(v)


class DenseRetriever:
    name = "dense"

    def __init__(self, chunks: list[Chunk], backend: str = "numpy", embedder: str = "bge-small"):
        self.chunks, self.backend, self.embedder = chunks, backend, embedder
        cached: dict[str, np.ndarray] = {}
        for meta in sorted(cache_dir(embedder).glob("chunks-*.json")):   # keyed by text, not by chunk size
            cached.update(_load(embedder, meta.stem))
        missing = [c.chunk_id for c in chunks if text_key(c.text) not in cached]
        if missing:
            raise DenseUnavailable(f"{embedder}: {len(missing)} of {len(chunks)} chunks have no cached vector "
                                   "(run scripts/build_embeddings.py)")
        self.z = _normalise(np.vstack([cached[text_key(c.text)] for c in chunks]))   # float16 round trip
        self.queries = _load(embedder, "queries")
        self.companies = np.array([c.company for c in chunks])
        self._qdrant = self._build_qdrant() if backend == "qdrant" else None

    def vector(self, query: str) -> np.ndarray:
        v = self.queries.get(text_key(query))
        if v is None:
            v = embed(self.embedder, [query], "query")[0]
            self.queries[text_key(query)] = v
        return v / max(float(np.linalg.norm(v)), 1e-12)

    def search(self, query: str, k: int = 50, company: str | None = None) -> list[tuple[int, float]]:
        q = self.vector(query)
        if self._qdrant is not None:
            return self._search_qdrant(q, k, company)
        sims = self.z @ q
        if company is not None:
            sims = np.where(self.companies == company, sims, -np.inf)
        idx = np.argsort(-sims, kind="stable")[:k]
        return [(int(i), float(sims[i])) for i in idx if np.isfinite(sims[i])]

    # -- Qdrant --------------------------------------------------------------
    def _build_qdrant(self):
        from qdrant_client import QdrantClient, models
        url = os.environ.get("QDRANT_URL")
        client = QdrantClient(url=url) if url else QdrantClient(location=":memory:")
        name = f"agent_holding_{self.embedder.replace('-', '_')}_{self.z.shape[1]}_{len(self.chunks)}"
        if client.collection_exists(name):
            client.delete_collection(name)
        client.create_collection(name, vectors_config=models.VectorParams(size=self.z.shape[1], distance=models.Distance.COSINE))
        if url:                                   # local mode filters without an index and warns if one is made
            client.create_payload_index(name, "company", field_schema=models.PayloadSchemaType.KEYWORD)
        for start in range(0, len(self.chunks), 256):
            part = range(start, min(start + 256, len(self.chunks)))
            client.upsert(name, points=[models.PointStruct(
                id=i, vector=self.z[i].tolist(),
                payload={"chunk_id": self.chunks[i].chunk_id, "company": self.chunks[i].company,
                         "fiscal_year": self.chunks[i].fiscal_year}) for i in part])
        self._models, self._collection = models, name
        return client

    def _search_qdrant(self, q: np.ndarray, k: int, company: str | None) -> list[tuple[int, float]]:
        m = self._models
        flt = m.Filter(must=[m.FieldCondition(key="company", match=m.MatchValue(value=company))]) if company else None
        res = self._qdrant.query_points(self._collection, query=q.tolist(), limit=k, query_filter=flt, with_payload=False)
        return [(int(p.id), float(p.score)) for p in res.points]
