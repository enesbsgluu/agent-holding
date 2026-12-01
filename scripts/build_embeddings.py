"""Embed the corpus chunks and every evaluation query once, and store the vectors in the repository.

    python scripts/build_embeddings.py --embedder bge-small                    # local, CPU, a few minutes
    GEMINI_API_KEY=... python scripts/build_embeddings.py --embedder gemini    # API, resumes where it stopped
    python scripts/build_embeddings.py --check                                 # CI: the default cache is complete

The vectors are committed so that CI and the offline evaluation are deterministic and need neither a model
download nor a key. Each vector is stored next to a hash of the exact text it embeds; a changed chunk or
question is a cache miss, and --check fails on it. Documents and queries are embedded in their own roles
(bge's query instruction, Gemini's RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY). Vectors are L2-normalised, float16.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_holding.retrieval.dense import EMBEDDERS, cache_dir, embed, text_key  # noqa: E402

GEMINI_BATCH, GEMINI_PAUSE = 100, 62.0      # the free tier allows about one full batch a minute
LOCAL_BATCH = 128


def embed_gemini(texts: list[str], role: str, key: str) -> np.ndarray:
    e = EMBEDDERS["gemini"]
    task = "RETRIEVAL_QUERY" if role == "query" else "RETRIEVAL_DOCUMENT"
    body = {"requests": [{"model": f"models/{e.model}", "content": {"parts": [{"text": t}]},
                          "taskType": task, "outputDimensionality": e.dims} for t in texts]}
    req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{e.model}:batchEmbedContents",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(12):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                v = np.array([x["values"] for x in json.loads(r.read())["embeddings"]], dtype=np.float32)
                return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)
        except urllib.error.HTTPError as err:
            if err.code in (429, 500, 503) and attempt < 11:
                wait = min(30 * (attempt + 1), 180)
                print(f"  {err.code}, waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            raise SystemExit(f"embedding request failed: {err.code} {err.read()[:300]!r}")
        except urllib.error.URLError:
            time.sleep(15)
    raise SystemExit("embedding request kept failing")


def queries() -> list[str]:
    from agent_holding.cli import build_holding
    from agent_holding.evals.data import qa
    h = build_holding()
    out: list[str] = []
    for q in qa():
        for s in [q["question"], *h.decompose(q["question"])]:
            if s not in out:
                out.append(s)
    return out


def store(embedder: str, name: str, keys: list[str], vecs: np.ndarray) -> None:
    d = cache_dir(embedder)
    d.mkdir(parents=True, exist_ok=True)
    e = EMBEDDERS[embedder]
    np.save(d / f"{name}.npy", vecs.astype(np.float16))
    (d / f"{name}.json").write_text(json.dumps({"model": e.model, "dims": e.dims, "keys": keys}, indent=0) + "\n", encoding="utf-8")


def load(embedder: str, name: str) -> tuple[list[str], np.ndarray]:
    d = cache_dir(embedder)
    if not (d / f"{name}.json").exists():
        return [], np.zeros((0, EMBEDDERS[embedder].dims), dtype=np.float32)
    keys = json.loads((d / f"{name}.json").read_text(encoding="utf-8"))["keys"]
    return keys, np.load(d / f"{name}.npy").astype(np.float32)


def fill(embedder: str, name: str, texts: list[str], role: str, check: bool) -> int:
    want = [text_key(t) for t in texts]
    have_keys, have = load(embedder, name)
    pos = set(have_keys)
    missing = [i for i, k in enumerate(want) if k not in pos]
    print(f"{embedder}/{name}: {len(texts)} texts, {len(texts) - len(missing)} cached, {len(missing)} missing", flush=True)
    if check or not missing:
        return len(missing)
    gemini = EMBEDDERS[embedder].kind == "gemini"
    key = os.environ.get("GEMINI_API_KEY")
    if gemini and not key:
        raise SystemExit("GEMINI_API_KEY is not set")
    batch = GEMINI_BATCH if gemini else LOCAL_BATCH
    keys, vecs = list(have_keys), [have]
    for start in range(0, len(missing), batch):
        part = missing[start:start + batch]
        t0 = time.time()
        chunk = [texts[i] for i in part]
        vecs.append(embed_gemini(chunk, role, key) if gemini else embed(embedder, chunk, role))
        keys += [want[i] for i in part]
        store(embedder, name, keys, np.vstack(vecs))          # save after every batch, so a stop can resume
        print(f"  {min(start + batch, len(missing))}/{len(missing)}", flush=True)
        if gemini and start + batch < len(missing):
            time.sleep(max(0.0, GEMINI_PAUSE - (time.time() - t0)))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", choices=sorted(EMBEDDERS), default="bge-small")
    ap.add_argument("--check", action="store_true", help="exit 1 if any chunk or query is not cached")
    a = ap.parse_args()
    from agent_holding.cli import _retrieval_config
    from agent_holding.ingest import load_chunks
    cc, _ = _retrieval_config()
    chunks = load_chunks(cc)
    missing = fill(a.embedder, f"chunks-{cc.max_chars}", [c.text for c in chunks], "document", a.check)
    missing += fill(a.embedder, "queries", queries(), "query", a.check)
    print(f"cache: {cache_dir(a.embedder).relative_to(ROOT)}")
    return 1 if (a.check and missing) else 0


if __name__ == "__main__":
    raise SystemExit(main())
