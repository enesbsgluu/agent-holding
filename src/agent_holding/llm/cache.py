"""Response cache keyed by model + prompt hash.

A rerun with the same model, stable prefix and prompt reads the stored answer
instead of calling the provider, so evaluation runs are reproducible and a
re-labelling pass only pays for what changed.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .base import Completion


class ResponseCache:
    def __init__(self, root: Path):
        self.root = root

    @staticmethod
    def key(model: str, stable: str, prompt: str, temperature: float) -> str:
        h = hashlib.sha256()
        for part in (model, stable, prompt, f"{temperature:.3f}"):
            h.update(hashlib.sha256(part.encode("utf-8")).digest())
        return h.hexdigest()

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> Completion | None:
        p = self._path(key)
        if not p.exists():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        return Completion(d["text"], d["model"], d.get("usage", {}))

    def put(self, key: str, c: Completion) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"text": c.text, "model": c.model, "usage": c.usage}), encoding="utf-8")
        tmp.replace(p)   # atomic: a crash never leaves a half-written entry


class CachedLLM:
    def __init__(self, inner, cache: ResponseCache):
        self.inner, self.cache = inner, cache
        self.name = inner.name

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 800, temperature: float = 0.0) -> Completion:
        k = ResponseCache.key(self.inner.name, stable, prompt, temperature)
        hit = self.cache.get(k)
        if hit is not None:
            return Completion(hit.text, hit.model, {**hit.usage, "cached": 1})
        c = self.inner.complete(stable, prompt, max_tokens=max_tokens, temperature=temperature)
        self.cache.put(k, c)
        return c
