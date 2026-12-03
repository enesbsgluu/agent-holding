"""The small-host settings of the local embedding model (the public demo runs with them)."""
from __future__ import annotations

import sys
import types

import numpy as np
import pytest

from agent_holding.retrieval import dense


@pytest.fixture
def stand_in(monkeypatch):
    """A fastembed that records how it was constructed and returns unit vectors."""
    made = []

    class TextEmbedding:
        def __init__(self, model, **options):
            made.append((model, options))

        def query_embed(self, texts, batch_size):
            return [np.ones(384) for _ in texts]

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=TextEmbedding))
    monkeypatch.setattr(dense, "_LOCAL_MODELS", {})
    monkeypatch.delenv("HOLDING_LOCAL_EMBED", raising=False)
    return made


def test_default_construction_is_unchanged(stand_in, monkeypatch):
    monkeypatch.delenv("HOLDING_EMBED_LEAN", raising=False)
    dense.warm_up()
    assert stand_in == [("BAAI/bge-small-en-v1.5", {})]


def test_lean_host_gets_one_thread_and_no_arena(stand_in, monkeypatch):
    monkeypatch.setenv("HOLDING_EMBED_LEAN", "1")
    assert dense.warm_up()
    assert stand_in == [("BAAI/bge-small-en-v1.5", {"threads": 1, "enable_cpu_mem_arena": False})]


def test_warm_up_reports_a_switched_off_model(stand_in, monkeypatch):
    monkeypatch.setenv("HOLDING_LOCAL_EMBED", "0")
    assert dense.warm_up() is False
    assert stand_in == []
