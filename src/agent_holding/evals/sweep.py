"""Eval-driven configuration search.

Every candidate configuration is scored on the DEV split only; the winner is
chosen by nDCG@10 (ties broken by Recall@5, then by simplicity) and only then
scored once on the held-out TEST split, next to the plain baselines.
"""
from __future__ import annotations

from dataclasses import asdict

from ..ingest import ChunkConfig, load_chunks
from ..retrieval import HybridRetriever, RetrievalConfig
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


def _complexity(rc: RetrievalConfig) -> int:
    return {"bm25": 0, "lsa": 1, "hybrid": 2}[rc.mode] + int(rc.rerank)


def run(log=print) -> dict:
    rows = []
    for size in CHUNK_SIZES:
        cc = ChunkConfig(max_chars=size)
        chunks = load_chunks(cc)
        base = HybridRetriever(chunks, RetrievalConfig(mode="hybrid", rerank=False))
        for rc in VARIANTS:
            r = evaluate("dev", cc, rc, chunks=chunks, retriever=base.with_config(rc))
            r.pop("misses_at_5")
            rows.append({"chunk_chars": size, **asdict(rc), **r})
            log(f"dev  chunk={size:<5} {rc.mode:<6} rerank={rc.rerank!s:<5} w=({rc.w_bm25},{rc.w_lsa})  "
                f"R@5={r['r5']:.3f} nDCG@10={r['ndcg10']:.3f} MRR={r['mrr']:.3f}")
    best = max(rows, key=lambda x: (x["ndcg10"], x["r5"], -_complexity(RetrievalConfig(**{k: x[k] for k in asdict(RetrievalConfig())}))))
    best_rc = RetrievalConfig(**{k: best[k] for k in asdict(RetrievalConfig())})
    best_cc = ChunkConfig(max_chars=best["chunk_chars"])
    log(f"selected on dev: chunk={best_cc.max_chars} {best_rc}")

    chunks = load_chunks(best_cc)
    base = HybridRetriever(chunks, RetrievalConfig(mode="hybrid", rerank=False))
    test = []
    labelled = [("BM25", RetrievalConfig(mode="bm25", rerank=False)),
                ("LSA", RetrievalConfig(mode="lsa", rerank=False)),
                ("Hybrid (RRF)", RetrievalConfig(mode="hybrid", rerank=False)),
                ("Hybrid + rerank", RetrievalConfig(mode="hybrid", rerank=True)),
                ("Selected on dev", best_rc)]
    for name, rc in labelled:
        r = evaluate("test", best_cc, rc, chunks=chunks, retriever=base.with_config(rc))
        test.append({"name": name, "chunk_chars": best_cc.max_chars, **asdict(rc), **r})
        log(f"test {name:<16} R@1={r['r1']:.3f} R@5={r['r5']:.3f} R@10={r['r10']:.3f} MRR={r['mrr']:.3f} nDCG@10={r['ndcg10']:.3f}")
    return {"dev_grid": rows, "selected": {"chunk_chars": best_cc.max_chars, **asdict(best_rc)}, "test": test}


def selected_configs(result: dict) -> tuple[ChunkConfig, RetrievalConfig]:
    s = dict(result["selected"])
    cc = ChunkConfig(max_chars=s.pop("chunk_chars"))
    return cc, RetrievalConfig(**s)

