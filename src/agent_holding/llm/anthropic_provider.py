"""Claude provider (live mode). Requires `pip install agent-holding[live]` and a
credential the Anthropic SDK can resolve (ANTHROPIC_API_KEY or an `ant auth login` profile).

Prompt caching: the stable prefix (rules, skills, retrieved sources) is sent as a
system block with a cache breakpoint; only the question changes per request, so
repeated questions over the same context read the prefix from cache.
"""
from __future__ import annotations

import os

from .base import Completion

DEFAULT_MODEL = os.environ.get("HOLDING_MODEL", "claude-opus-5-5")


class RefusedError(RuntimeError):
    pass


class ClaudeLLM:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", max_retries: int = 5):
        import anthropic  # optional dependency, imported only in live mode

        # The SDK retries connection errors, 408/409/429 and 5xx with exponential back-off.
        self.client = anthropic.Anthropic(max_retries=max_retries)
        self.model, self.effort = model, effort
        self.name = f"claude:{model}"

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 2000, temperature: float = 0.0) -> Completion:
        # `temperature` is part of the cache key only; current Claude models reject sampling parameters.
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                      # a policy decline is retried on a fallback model server-side
            output_config={"effort": self.effort},
            system=[{"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason == "refusal":
            raise RefusedError(getattr(resp.stop_details, "category", None) or "refusal")
        text = "".join(b.text for b in resp.content if b.type == "text")
        u = resp.usage
        usage = {
            "input": u.input_tokens,
            "output": u.output_tokens,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
        }
        return Completion(text, resp.model, usage)
