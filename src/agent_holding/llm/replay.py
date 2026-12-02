"""Replay-only provider for CI (docs/RUNTIME.md "Offline and live in CI").

General agents cannot be imitated by the offline extractive model, so CI replays live replies recorded in the
response cache. A miss is an error, never a live call: a changed prompt cannot pass CI without a new, dated
recording run.
"""
from __future__ import annotations

from .base import Completion
from .cache import ResponseCache


class ReplayMiss(RuntimeError):
    pass


class ReplayLLM:
    def __init__(self, model: str, cache: ResponseCache):
        self.name, self.cache = model, cache

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 800, temperature: float = 0.0) -> Completion:
        key = ResponseCache.key(self.name, stable, prompt, temperature)
        hit = self.cache.get(key)
        if hit is None:
            raise ReplayMiss(f"no recording for {self.name} key {key[:12]}; the prompt changed - record again "
                             f"with a dated live run")
        return Completion(hit.text, hit.model, {**hit.usage, "replayed": 1})
