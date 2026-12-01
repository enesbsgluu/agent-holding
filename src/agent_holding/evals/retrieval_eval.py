from __future__ import annotations

from ..ingest import ChunkConfig, load_chunks
from ..retrieval import HybridRetriever, RetrievalConfig
from .data import qa, relevant_ids
from .metrics import mrr, ndcg_at_k, recall_at_k

K_EVAL = 20


def evaluate(split: str, chunk_cfg: ChunkConfig, ret_cfg: RetrievalConfig, chunks=None, retriever=None) -> dict:
    chunks = chunks or load_chunks(chunk_cfg)
    retriever = retriever or HybridRetriever(chunks, ret_cfg)
    items = qa(split)
    rows, misses = [], []
    for q in items:
        rel = relevant_ids(q, chunks)
        if not rel:
            raise ValueError(f"{q['id']}: evidence not found in any chunk")
        ranked = [h.chunk.chunk_id for h in retriever.search(q["question"], k=K_EVAL)]
        row = {"r1": recall_at_k(ranked, rel, 1), "r5": recall_at_k(ranked, rel, 5),
               "r10": recall_at_k(ranked, rel, 10), "mrr": mrr(ranked, rel), "ndcg10": ndcg_at_k(ranked, rel, 10)}
        rows.append(row)
        if not row["r5"]:
            misses.append(q["id"])
    n = len(rows)
    agg = {m: round(sum(r[m] for r in rows) / n, 4) for m in rows[0]}
    return {"split": split, "n": n, "chunks": len(chunks), **agg, "misses_at_5": misses}
