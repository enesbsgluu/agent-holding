"""Build the MD&A corpus from SEC 10-K filings.

Each source document is an adapter output: the raw filing is read as-is, the
MD&A section (Item 7) is extracted, and a MANIFEST entry records the source
file, its SHA-256 and byte count, so every chunk can be traced back to the
exact filing it came from.

Usage:
    python scripts/build_corpus.py --src <folder with 10-K .htm files>
    python scripts/build_corpus.py --download   # fetch the filings listed in data/filings.json

SEC asks automated clients to identify themselves. --download reads the
User-Agent from the SEC_USER_AGENT environment variable and refuses to run
without it.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data" / "corpus"
FILINGS = ROOT / "data" / "filings.json"

BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "td"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in BLOCK_TAGS:
            self.parts.append("\n" if tag != "td" else " ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag in BLOCK_TAGS and tag != "td":
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    text = html.unescape("".join(p.parts)).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    lines = [ln.strip() for ln in text.split("\n")]
    out, blank = [], 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank == 1:
                out.append("")
            continue
        blank = 0
        out.append(ln)
    return "\n".join(out).strip()


START = re.compile(r"item\s*7\s*[.:\-–—]?\s*management['’]?s\s+discussion", re.I)
END = re.compile(r"item\s*(7a|8)\s*[.:\-–—]?\s*(quantitative|financial\s+statements)", re.I)


def extract_mdna(text: str) -> str:
    """Return the longest Item 7 → Item 7A/8 span (the first hit is usually the table of contents)."""
    best = ""
    for m in START.finditer(text):
        end = END.search(text, m.end())
        span = text[m.start(): end.start() if end else m.start() + 400_000]
        if len(span) > len(best):
            best = span
    return best.strip()


def decode(raw: bytes) -> str:
    """Older EDGAR filings are often windows-1252, not UTF-8; try strict UTF-8 first."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def normalise(text: str) -> str:
    """Typographic quotes/dashes to ASCII so lexical retrieval and number matching see one form."""
    table = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-",
             "•": "-", "®": "", "™": "", " ": " "}
    return text.translate(str.maketrans(table))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def build(src: Path) -> None:
    meta = json.loads(FILINGS.read_text(encoding="utf-8"))
    CORPUS.mkdir(parents=True, exist_ok=True)
    manifest = []
    for f in meta:
        path = src / f["file"]
        raw = path.read_bytes()
        text = normalise(extract_mdna(html_to_text(decode(raw))))
        if len(text) < 5_000:
            print(f"skip {f['company']}: MD&A not found ({len(text)} chars)", file=sys.stderr)
            continue
        doc_id = f"{slug(f['company'])}-{f['fiscal_year']}"
        out = CORPUS / f"{doc_id}.txt"
        header = f"# {f['company']} - Form 10-K FY{f['fiscal_year']} - Item 7 MD&A\n# source: {f['url']}\n\n"
        out.write_bytes((header + text + "\n").encode("utf-8"))   # LF on every OS, so text_sha256 is portable
        manifest.append({
            "doc_id": doc_id, "company": f["company"], "fiscal_year": f["fiscal_year"],
            "source_url": f["url"], "source_sha256": hashlib.sha256(raw).hexdigest(),
            "source_bytes": len(raw), "text_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
            "text_chars": len(text),
        })
        print(f"{doc_id}: {len(text):,} chars")
    (CORPUS / "MANIFEST.json").write_bytes((json.dumps(manifest, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


def download(dest: Path) -> None:
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua:
        sys.exit("Set SEC_USER_AGENT (e.g. 'YourOrg contact@example.com') as SEC requires.")
    dest.mkdir(parents=True, exist_ok=True)
    for f in json.loads(FILINGS.read_text(encoding="utf-8")):
        target = dest / f["file"]
        if target.exists():
            continue
        req = urllib.request.Request(f["url"], headers={"User-Agent": ua})
        with urllib.request.urlopen(req, timeout=60) as r:
            target.write_bytes(r.read())
        time.sleep(0.2)  # stay well under SEC's 10 requests/second


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=ROOT / ".cache" / "filings")
    ap.add_argument("--download", action="store_true")
    a = ap.parse_args()
    if a.download:
        download(a.src)
    build(a.src)
