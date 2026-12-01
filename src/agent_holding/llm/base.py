from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Completion:
    text: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)   # input/output/cache_read/cache_write tokens


class ModelBlocked(RuntimeError):
    """The provider returned no answer because of a safety or policy block. The request gets
    its own status; it is not a crash and not a validation failure."""


class LLM(Protocol):
    """Provider-agnostic interface. `stable` is the cacheable prefix (system rules,
    skills, retrieved context); `prompt` is the per-request part."""

    name: str

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 800, temperature: float = 0.0) -> Completion: ...
