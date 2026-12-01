"""Load the corpus and split it into paragraph-aware chunks.

Chunks are built from whole paragraphs up to a character budget, with an
overlap of trailing paragraphs, so a sentence is never cut in half and a fact
near a boundary appears in both neighbouring chunks.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .types import Chunk

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data" / "corpus"

_NOISE = re.compile(r"^(table of contents|\d{1,3}|page \d+)$", re.I)


@dataclass(frozen=True)
class ChunkConfig:
    max_chars: int = 1200
    overlap_paras: int = 1


def load_manifest(corpus: Path = CORPUS) -> list[dict]:
    return json.loads((corpus / "MANIFEST.json").read_text(encoding="utf-8"))


def paragraphs(text: str) -> list[str]:
    body = "\n".join(ln for ln in text.splitlines() if not ln.startswith("# "))
    out = []
    for para in re.split(r"\n\s*\n", body):
        para = re.sub(r"\s+", " ", para).strip()
        if para and not _NOISE.match(para):
            out.append(para)
    return out


def _split_long(para: str, max_chars: int) -> list[str]:
    if len(para) <= max_chars:
        return [para]
    sents = re.split(r"(?<=[.;])\s+(?=[A-Z(])", para)
    out, cur = [], ""
    for s in sents:
        if cur and len(cur) + len(s) + 1 > max_chars:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def chunk_document(doc: dict, text: str, cfg: ChunkConfig) -> list[Chunk]:
    paras = [p for para in paragraphs(text) for p in _split_long(para, cfg.max_chars)]
    chunks, cur, i = [], [], 0
    while i < len(paras):
        cur_len = sum(len(p) + 1 for p in cur)
        if cur and cur_len + len(paras[i]) > cfg.max_chars:
            chunks.append(" ".join(cur))
            cur = cur[-cfg.overlap_paras:] if cfg.overlap_paras else []
            # an overlap paragraph that alone fills the budget would loop forever
            if sum(len(p) + 1 for p in cur) + len(paras[i]) > cfg.max_chars:
                cur = []
            continue
        cur.append(paras[i])
        i += 1
    if cur:
        chunks.append(" ".join(cur))
    return [
        Chunk(f"{doc['doc_id']}#{n}", doc["doc_id"], doc["company"], doc["fiscal_year"], t, doc.get("source_url", ""))
        for n, t in enumerate(chunks)
    ]


def load_chunks(cfg: ChunkConfig = ChunkConfig(), corpus: Path = CORPUS) -> list[Chunk]:
    out: list[Chunk] = []
    for doc in load_manifest(corpus):
        text = (corpus / f"{doc['doc_id']}.txt").read_text(encoding="utf-8")
        out.extend(chunk_document(doc, text, cfg))
    return out
