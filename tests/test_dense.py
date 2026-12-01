"""Dense retrieval over a synthetic vector cache: exact numpy search, the Qdrant backend, company filters,
and what happens when a query has no vector and no key."""
import json

import numpy as np
import pytest

from agent_holding.retrieval import HybridRetriever, RetrievalConfig
from agent_holding.retrieval import dense as D


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


@pytest.fixture
def cache(tmp_path, monkeypatch, chunks):
    """Write a tiny cache: each chunk gets a direction, two queries point at known chunks."""
    monkeypatch.setattr(D, "CACHE_ROOT", tmp_path)
    # a test embedder: 8 dims, API kind, so an uncached query without a key is DenseUnavailable
    monkeypatch.setattr(D, "EMBEDDERS", {"bge-small": D.Embedder("bge-small", "test/vectors", 8, "gemini")})
    rng = np.random.default_rng(0)
    vecs = np.stack([_unit(rng.normal(size=8)) for _ in chunks])
    d = D.cache_dir()
    d.mkdir(parents=True)
    np.save(d / "chunks-1200.npy", vecs.astype(np.float16))
    (d / "chunks-1200.json").write_text(json.dumps({"keys": [D.text_key(c.text) for c in chunks]}), encoding="utf-8")
    queries = {"sales growth at Bolt": vecs[3] + 0.05 * vecs[0], "margin pressure": vecs[1]}
    np.save(d / "queries.npy", np.stack([_unit(v) for v in queries.values()]).astype(np.float16))
    (d / "queries.json").write_text(json.dumps({"keys": [D.text_key(q) for q in queries]}), encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return vecs


def test_exact_search_finds_the_nearest_chunk(chunks, cache):
    r = D.DenseRetriever(chunks)
    assert r.search("margin pressure", k=1)[0][0] == 1
    assert r.search("sales growth at Bolt", k=1)[0][0] == 3


def test_company_filter_restricts_the_search(chunks, cache):
    r = D.DenseRetriever(chunks)
    hits = r.search("sales growth at Bolt", k=10, company="Acme Foods")
    assert hits and all(chunks[i].company == "Acme Foods" for i, _ in hits)


def test_qdrant_backend_matches_numpy(chunks, cache):
    pytest.importorskip("qdrant_client")
    exact = D.DenseRetriever(chunks)
    vdb = D.DenseRetriever(chunks, backend="qdrant")          # QDRANT_URL set in CI: a real server
    for q in ("margin pressure", "sales growth at Bolt"):
        assert [i for i, _ in vdb.search(q, k=4)] == [i for i, _ in exact.search(q, k=4)]
        assert [i for i, _ in vdb.search(q, k=3, company="Bolt Beverages")] == \
               [i for i, _ in exact.search(q, k=3, company="Bolt Beverages")]


def test_unseen_query_without_key_falls_back_to_the_other_engines(chunks, cache):
    r = HybridRetriever(chunks, RetrievalConfig(mode="bm25+dense", rerank=False))
    hits = r.search("advertising expense energy drink", k=2)        # not in the query cache, no key
    assert hits[0].chunk.chunk_id == "bolt-2010#1" and r.dense_skipped == 1
    assert set(hits[0].ranks) == {"bm25"}
    known = r.search("margin pressure", k=1)
    assert "dense" in known[0].ranks and r.dense_skipped == 1


def test_missing_chunk_vectors_are_an_error(chunks, cache):
    with pytest.raises(D.DenseUnavailable):
        D.DenseRetriever(chunks + [chunks[0].__class__("new#0", "new", "New Co", 2010, "unseen text")])


def test_with_config_reuses_the_dense_index(chunks, cache):
    base = HybridRetriever(chunks, RetrievalConfig(mode="hybrid", rerank=False), engines=("dense",))
    r = base.with_config(RetrievalConfig(mode="all", rerank=True))
    assert r.dense is base.dense
    with pytest.raises(ValueError):
        base.with_config(RetrievalConfig(mode="dense", dense_backend="qdrant"))
