"""Eval-driven configuration search.

Every candidate configuration is scored on the DEV split only; the winner is
chosen by nDCG@10 (ties broken by Recall@5, then by simplicity) and only then
scored once on the held-out TEST split, next to the plain baselines.

Neural dense variants run only at chunk sizes whose vectors are in the committed
embedding cache (scripts/build_embeddings.py); the others are skipped and logged.
"""
from __future__ import annotations

from dataclasses import asdict, replace

from ..ingest import ChunkConfig, load_chunks
from ..retrieval import HybridRetriever, RetrievalConfig
from ..retrieval.dense import EMBEDDERS, DenseUnavailable
from .retrieval_eval import evaluate

CHUNK_SIZES = (600, 1200, 2000)
VARIANTS = [
    RetrievalConfig(mode="bm25", rerank=False),
    RetrievalConfig(mode="bm25", rerank=True),
    RetrievalConfig(mode="lsa", rerank=False),
    RetrievalConfig(mode="hybrid", rerank=False),
    RetrievalConfig(mode="hybrid", rerank=True),
    RetrievalConfig(mode="hybrid", rerank=True, w_bm25=2.0, w_lsa=1.0),
    RetrievalConfig(mode="hybrid", rerank=True, w_bm25=1.0, w_lsa=2.0),
]
DENSE_VARIANTS = [
    RetrievalConfig(mode="dense", rerank=False),
    RetrievalConfig(mode="dense", rerank=True),
    RetrievalConfig(mode="bm25+dense", rerank=False),
    RetrievalConfig(mode="bm25+dense", rerank=True),
    RetrievalConfig(mode="bm25+dense", rerank=True, w_bm25=2.0, w_dense=1.0),
    RetrievalConfig(mode="bm25+dense", rerank=True, w_bm25=1.0, w_dense=2.0),
    RetrievalConfig(mode="all", rerank=True),
    RetrievalConfig(mode="all", rerank=True, w_bm25=2.0, w_lsa=1.0, w_dense=1.0),
]
COMPLEXITY = {"bm25": 0, "lsa": 1, "dense": 1, "hybrid": 2, "bm25+dense": 2, "all": 3}


def _complexity(rc: RetrievalConfig) -> int:
    return COMPLEXITY[rc.mode] + int(rc.rerank)


def _bases(chunks, log, size) -> dict[str, HybridRetriever]:
    """One set of indexes per embedder whose vectors cover these chunks; BM25 and LSA are shared."""
    plain = HybridRetriever(chunks, RetrievalConfig(mode="hybrid", rerank=False))
    out = {"": plain}
    for name in EMBEDDERS:
        try:
            from ..retrieval.dense import DenseRetriever
            b = plain.with_config(RetrievalConfig(mode="hybrid", rerank=False))
            b.dense = DenseRetriever(chunks, embedder=name)
            b.cfg = RetrievalConfig(mode="hybrid", rerank=False, embedder=name)
            out[name] = b
        except DenseUnavailable as e:
            log(f"dev  chunk={size:<5} dense variants skipped: {e}")
    return out


def _variants(bases: dict) -> list[tuple[str, RetrievalConfig]]:
    out = [("", rc) for rc in VARIANTS]
    for name in bases:
        if name:
            out += [(name, replace(rc, embedder=name)) for rc in DENSE_VARIANTS]
    return out


def run(log=print) -> dict:
    rows = []
    for size in CHUNK_SIZES:
        cc = ChunkConfig(max_chars=size)
        chunks = load_chunks(cc)
        bases = _bases(chunks, log, size)
        for base_name, rc in _variants(bases):
            r = evaluate("dev", cc, rc, chunks=chunks, retriever=bases[base_name].with_config(rc))
            r.pop("misses_at_5")
            rows.append({"chunk_chars": size, **asdict(rc), **r})
            emb = f" {rc.embedder}" if base_name else ""
            log(f"dev  chunk={size:<5} {rc.mode:<10}{emb:<10} rerank={rc.rerank!s:<5} w=({rc.w_bm25},{rc.w_lsa},{rc.w_dense})  "
                f"R@5={r['r5']:.3f} nDCG@10={r['ndcg10']:.3f} MRR={r['mrr']:.3f}")
    best = max(rows, key=lambda x: (x["ndcg10"], x["r5"], -_complexity(RetrievalConfig(**{k: x[k] for k in asdict(RetrievalConfig())}))))
    best_rc = RetrievalConfig(**{k: best[k] for k in asdict(RetrievalConfig())})
    best_cc = ChunkConfig(max_chars=best["chunk_chars"])
    log(f"selected on dev: chunk={best_cc.max_chars} {best_rc}")

    chunks = load_chunks(best_cc)
    bases = _bases(chunks, log, best_cc.max_chars)
    test = []
    labelled = [("BM25", RetrievalConfig(mode="bm25", rerank=False)),
                ("LSA", RetrievalConfig(mode="lsa", rerank=False)),
                ("Hybrid (RRF)", RetrievalConfig(mode="hybrid", rerank=False)),
                ("Hybrid + rerank", RetrievalConfig(mode="hybrid", rerank=True))]
    for name in bases:
        if name:
            model = EMBEDDERS[name].model.split("/")[-1]
            labelled += [(f"Dense ({model})", RetrievalConfig(mode="dense", rerank=False, embedder=name)),
                         (f"BM25 + dense ({model}) + rerank", RetrievalConfig(mode="bm25+dense", rerank=True, embedder=name))]
    labelled.append(("Selected on dev", best_rc))
    for name, rc in labelled:
        key = rc.embedder if rc.mode in ("dense", "bm25+dense", "all") else ""
        r = evaluate("test", best_cc, rc, chunks=chunks, retriever=bases[key].with_config(rc))
        test.append({"name": name, "chunk_chars": best_cc.max_chars, **asdict(rc), **r})
        log(f"test {name:<26} R@1={r['r1']:.3f} R@5={r['r5']:.3f} R@10={r['r10']:.3f} MRR={r['mrr']:.3f} nDCG@10={r['ndcg10']:.3f}")
    return {"dev_grid": rows, "selected": {"chunk_chars": best_cc.max_chars, **asdict(best_rc)}, "test": test}


def selected_configs(result: dict) -> tuple[ChunkConfig, RetrievalConfig]:
    s = dict(result["selected"])
    cc = ChunkConfig(max_chars=s.pop("chunk_chars"))
    return cc, RetrievalConfig(**s)
