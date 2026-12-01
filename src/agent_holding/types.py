from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Chunk:
    chunk_id: str          # "<doc_id>#<index>"
    doc_id: str
    company: str
    fiscal_year: int
    text: str
    source_url: str = ""


@dataclass
class Hit:
    chunk: Chunk
    score: float
    ranks: dict[str, int] = field(default_factory=dict)   # rank per retriever, for inspection


@dataclass
class Answer:
    text: str
    citations: list[str]                    # chunk ids
    model: str
    refused: bool = False
    notes: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
