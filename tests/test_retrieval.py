from agent_holding.evals.data import qa, relevant_ids, split_of
from agent_holding.evals.metrics import mrr, ndcg_at_k, recall_at_k
from agent_holding.ingest import ChunkConfig, chunk_document, load_chunks
from agent_holding.retrieval import BM25, rrf_fuse
from agent_holding.retrieval.text import terms


def test_rrf_rewards_agreement():
    fused = rrf_fuse({"a": [1, 2, 3], "b": [2, 1, 4]}, k=60)
    order = [i for i, _, _ in fused]
    assert set(order[:2]) == {1, 2}
    assert order.index(3) > order.index(2) and 4 in order


def test_rrf_weights_shift_order():
    fused = rrf_fuse({"a": [1, 2], "b": [2, 1]}, k=60, weights={"a": 2.0})
    assert fused[0][0] == 1


def test_bm25_finds_the_exact_passage(chunks):
    bm = BM25(chunks)
    top = bm.search("why did gross margin decline commodity costs", 3)
    assert chunks[top[0][0]].chunk_id == "acme-2010#1"


def test_terms_keep_numbers_and_join_inflections():
    t = terms("Net sales increased 13.8% and increases continued")
    assert "13.8%" in t
    assert t.count("increas") == 2


def test_chunker_respects_budget_and_overlap():
    doc = {"doc_id": "d", "company": "D", "fiscal_year": 2010}
    paras = [f"Paragraph {i} says sales rose {i}% because of pricing." for i in range(30)]
    out = chunk_document(doc, "\n\n".join(paras), ChunkConfig(max_chars=200, overlap_paras=1))
    assert all(len(c.text) <= 200 for c in out)
    # the last paragraph of chunk n is the first paragraph of chunk n+1
    for a, b in zip(out, out[1:]):
        assert a.text.split(". ")[-1].rstrip(".") in b.text


def test_every_gold_item_has_evidence_in_the_corpus():
    chunks = load_chunks(ChunkConfig())
    missing = [q["id"] for q in qa() if not relevant_ids(q, chunks)]
    assert not missing


def test_split_is_stable_and_balanced():
    ids = [q["id"] for q in qa()]
    assert split_of("q01") == split_of("q01")
    n_test = sum(split_of(i) == "test" for i in ids)
    assert 0.3 < n_test / len(ids) < 0.7


def test_metrics():
    assert recall_at_k(["x", "y"], {"y"}, 1) == 0 and recall_at_k(["x", "y"], {"y"}, 2) == 1
    assert mrr(["x", "y"], {"y"}) == 0.5
    assert ndcg_at_k(["y"], {"y"}, 10) == 1.0
