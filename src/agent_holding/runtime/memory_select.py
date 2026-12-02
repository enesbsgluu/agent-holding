"""M3.1 memory selection (docs/RUNTIME.md): the writer gets the k memory entries nearest to the message, not all.

Cosine over gemini-embedding-2 vectors (multilingual: English messages reach Turkish entries). Documents use the
retrieval-document task, the message the retrieval-query task. Every vector is cached by text under `cache` and the
cache is committed, so CI selects offline; offline, a text without a cached vector raises MissingVector instead of
calling the API. The repository's BM25 is not used here: its tokenizer reads ASCII letters only.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np

from ..retrieval.dense import text_key

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "data" / "embeddings" / "social-gemini-embedding-2-768"


class MissingVector(RuntimeError):
    """A text has no cached vector and live embedding is off."""


def gemini_embed(texts: list[str], role: str) -> np.ndarray:
    from ..retrieval.dense import embed
    return embed("gemini", texts, role)


class MemorySelector:
    def __init__(self, memory: dict[str, str], k: int = 3, cache: Path = CACHE,
                 embed: Callable[[list[str], str], np.ndarray] = gemini_embed, live: bool = False):
        self.ids, self.k, self.cache, self.embed, self.live = list(memory), k, Path(cache), embed, live
        self.vec = {role: self._load(role) for role in ("document", "query")}
        texts = [memory[i] for i in self.ids]
        self._ensure("document", texts)
        self.docs = np.vstack([self._unit(self.vec["document"][text_key(t)]) for t in texts])

    # -- cache ------------------------------------------------------------------------------------------------
    def _paths(self, role: str) -> tuple[Path, Path]:
        return self.cache / f"{role}s.json", self.cache / f"{role}s.npy"

    def _load(self, role: str) -> dict[str, np.ndarray]:
        meta, mat = self._paths(role)
        if not meta.exists():
            return {}
        keys = json.loads(meta.read_text(encoding="utf-8"))["keys"]
        return dict(zip(keys, np.load(mat).astype(np.float32)))

    def _save(self, role: str) -> None:
        self.cache.mkdir(parents=True, exist_ok=True)
        meta, mat = self._paths(role)
        keys = sorted(self.vec[role])
        meta.write_text(json.dumps({"keys": keys}) + "\n", encoding="utf-8", newline="\n")
        np.save(mat, np.vstack([self.vec[role][k] for k in keys]).astype(np.float32))

    def _ensure(self, role: str, texts: list[str]) -> None:
        missing = [t for t in dict.fromkeys(texts) if text_key(t) not in self.vec[role]]
        if not missing:
            return
        if not self.live:
            raise MissingVector(f"{len(missing)} {role} text(s) have no cached vector in {self.cache}")
        for t, v in zip(missing, self.embed(missing, role)):
            self.vec[role][text_key(t)] = np.asarray(v, dtype=np.float32)
        self._save(role)

    @staticmethod
    def _unit(v: np.ndarray) -> np.ndarray:
        return v / max(float(np.linalg.norm(v)), 1e-12)

    # -- selection --------------------------------------------------------------------------------------------
    def select(self, text: str) -> list[str]:
        self._ensure("query", [text])
        sims = self.docs @ self._unit(self.vec["query"][text_key(text)])
        order = sorted(range(len(self.ids)), key=lambda i: (-float(sims[i]), i))
        return [self.ids[i] for i in order[: self.k]]
