"""M3.1 memory selection (docs/RUNTIME.md): the k nearest memory entries by cosine of cached embeddings; offline
without a cached vector it fails instead of calling the API. Written before the code."""
import numpy as np
import pytest

from agent_holding.runtime.memory_select import MemorySelector, MissingVector

MEMORY = {"kesif#1": "Keşif randevusu formdan alınır.", "teklif#1": "Teklif keşiften sonra verilir.",
          "bakim#1": "Yağlı yüzey yılda bir silinir.", "kariyer#1": "İş başvuruları kariyer sayfasından."}
VEC = {"Keşif randevusu formdan alınır.": [1, 0, 0, 0], "Teklif keşiften sonra verilir.": [0.8, 0.6, 0, 0],
       "Yağlı yüzey yılda bir silinir.": [0, 0, 1, 0], "İş başvuruları kariyer sayfasından.": [0, 0, 0, 1],
       "Keşfe geliyor musunuz?": [0.9, 0.1, 0.1, 0], "Bakım nasıl?": [0, 0.1, 1, 0]}


def fake_embed(texts, role):
    return np.array([VEC[t] for t in texts], dtype=np.float32)


def test_the_k_nearest_entries_in_order(tmp_path):
    s = MemorySelector(MEMORY, k=2, cache=tmp_path, embed=fake_embed, live=True)
    assert s.select("Keşfe geliyor musunuz?") == ["kesif#1", "teklif#1"]
    assert s.select("Bakım nasıl?")[0] == "bakim#1"


def test_vectors_are_cached_and_reused_offline(tmp_path):
    MemorySelector(MEMORY, k=2, cache=tmp_path, embed=fake_embed, live=True).select("Bakım nasıl?")
    calls = []

    def no_api(texts, role):
        calls.append(texts)
        raise AssertionError("offline selection called the embedder")
    offline = MemorySelector(MEMORY, k=2, cache=tmp_path, embed=no_api, live=False)
    assert offline.select("Bakım nasıl?")[0] == "bakim#1" and calls == []


def test_offline_without_a_cached_vector_fails(tmp_path):
    MemorySelector(MEMORY, k=2, cache=tmp_path, embed=fake_embed, live=True)        # documents cached only
    offline = MemorySelector(MEMORY, k=2, cache=tmp_path, embed=fake_embed, live=False)
    with pytest.raises(MissingVector):
        offline.select("Keşfe geliyor musunuz?")
    with pytest.raises(MissingVector):
        MemorySelector({**MEMORY, "yeni#1": "Bakım nasıl?"}, k=2, cache=tmp_path / "empty", embed=fake_embed,
                       live=False)


def test_query_and_document_roles_are_kept_apart(tmp_path):
    roles = []

    def spy(texts, role):
        roles.append(role)
        return fake_embed(texts, role)
    s = MemorySelector(MEMORY, k=1, cache=tmp_path, embed=spy, live=True)
    s.select("Bakım nasıl?")
    assert roles == ["document", "query"]
