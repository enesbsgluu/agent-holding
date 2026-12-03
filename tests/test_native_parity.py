"""M6: the optional Rust grounding functions against the Python reference.

Skipped when the extension is not installed (the existing CI jobs, the image).
"""
from __future__ import annotations

import json
import random
import sys
import unicodedata
from pathlib import Path

import pytest
import yaml

from agent_holding.evals.answer_eval import evaluate, mutate
from agent_holding.orchestrator import Holding
from agent_holding.security import output_guard as og

native = pytest.importorskip("agent_holding_native")
ROOT = Path(__file__).resolve().parents[1]
FUZZ_CASES = 20_000


def python(name, *args):
    return og.PYTHON[name](*args)


def compare(answer: str, cited: str) -> list[str]:
    """Names of the functions on which the two paths disagree for this pair."""
    bad = [n for n in ("numbers", "bare_years", "dates")
           for text in (answer, cited) if getattr(native, n)(text) != python(n, text)]
    if native.misbound_numbers(answer, cited) != python("misbound_numbers", answer, cited):
        bad.append("misbound_numbers")
    for skip in (set(), set(sorted(python("numbers", answer))[:1])):
        if native.direction_mismatches(answer, cited, skip) != python("direction_mismatches", answer, cited, skip):
            bad.append("direction_mismatches")
    return bad


def assert_same(pairs) -> int:
    checked, bad = 0, []
    for answer, cited in pairs:
        checked += 1
        if names := compare(answer, cited):
            bad.append((names, answer[:160], cited[:160]))
    assert not bad, f"{len(bad)} of {checked} differ, first: {bad[:3]}"
    return checked


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def gold_texts() -> list[str]:
    """Every string of the gold sets and of the recorded model replies."""
    out = []
    for path in sorted([*ROOT.glob("data/gold/**/*"), *ROOT.glob("data/recordings/**/*.json")]):
        if path.suffix in (".yaml", ".yml"):
            out += strings(yaml.safe_load(path.read_text(encoding="utf-8")))
        elif path.suffix == ".json":
            out += strings(json.loads(path.read_text(encoding="utf-8")))
        elif path.suffix == ".jsonl":
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out += strings(json.loads(line))
    return out


def test_every_chunk_text():
    texts = [c.text for c in Holding().chunks]
    assert assert_same(zip(texts, texts[1:] + texts[:1])) == len(texts) > 100


def test_released_answers_and_their_mutations():
    holding = Holding()
    rng = random.Random(7)
    pairs = []
    for split in ("dev", "test"):
        for row in evaluate(holding, split)["rows"]:
            cited = " ".join(holding.by_id[c].text for c in row["citations"] if c in holding.by_id)
            pairs.append((row["answer"], cited))
            for _ in range(25):
                bad = mutate(row["answer"], rng)
                if bad:
                    pairs.append((bad, cited))
    assert assert_same(pairs) > 500


def test_gold_sets_and_recordings():
    texts = gold_texts()
    assert any("ı" in t or "ş" in t for t in texts), "the Turkish gold texts are in the corpus"
    rng = random.Random(11)
    pairs = [*zip(texts, texts[1:] + texts[:1]), *((t, t) for t in texts),
             *((rng.choice(texts), rng.choice(texts)) for _ in range(500))]
    assert assert_same(pairs) > 1000


PIECES = [
    "0", "1", "5", "7", "9", "12", "31", "19", "20", "2010", "1948", "1,093", "13.8", "7.0", "000", "$", "%", ",",
    ".", ":", ";", "(", ")", "#", "_", "-", "'", " ", " ", " ", "  ", "\n", "\t", " ", " ", "\u001c",
    "percent", "pp", "percentage", "points", "million", "Billion", "THOUSAND", "trillion", "mıllion", "mİllion",
    "thouſand", "sales", "net", "volume", "price", "increased", "rose", "fell", "declined", "not", "didn't",
    "and", "or", "while", "approximately", "per", "December", "Dec", "Sept", "may", "in", "fiscal", "the",
    "İ", "ı", "ş", "ğ", "é", "ß", "Σ", "٣", "۵", "१", "１", "²", "½", "Ⅻ", "三", "́", "​", "🙂", "٪", "％",
]


def fuzz_text(rng: random.Random) -> str:
    glue = ["", "", " ", " "]
    return "".join(rng.choice(PIECES) + rng.choice(glue) for _ in range(rng.randint(0, 28)))


def test_seeded_fuzz():
    rng = random.Random(20261203)
    assert assert_same((fuzz_text(rng), fuzz_text(rng)) for _ in range(FUZZ_CASES)) == FUZZ_CASES


def test_every_code_point_classifies_alike():
    """Digit, word character and white space, as seen through `numbers`, for every character this
    interpreter knows; the ones it does not know are routed to Python (next test)."""
    bad = []
    for code in range(sys.maxunicode + 1):
        if 0xD800 <= code <= 0xDFFF:
            continue
        c = chr(code)
        if unicodedata.category(c) == "Cn":
            continue
        for text in (c, c + "5", "5" + c + "%"):
            if native.numbers(text) != python("numbers", text):
                bad.append(f"U+{code:04X}")
                break
    assert not bad, f"{len(bad)} code points differ, first: {bad[:12]}"


def test_a_character_newer_than_the_interpreter_is_read_by_python():
    unknown = next(chr(i) for i in range(0x1C89, sys.maxunicode) if unicodedata.category(chr(i)) == "Cn")
    for text in (unknown + "5 and 7%", "sales rose 7%" + unknown):
        assert og._newer_than_interpreter(text)
        assert og.numbers(text) == python("numbers", text)
        assert og.direction_mismatches(text, "sales fell 7%") == python("direction_mismatches", text, "sales fell 7%")
    assert not og._newer_than_interpreter("net satışlar İzmir'de 7%")


def test_a_lone_surrogate_falls_back_to_python():
    text = "sales rose 7% \ud800"
    assert og.numbers(text) == python("numbers", text)


def test_a_failing_extension_does_not_release(monkeypatch):
    def boom(*_):
        raise RuntimeError("native grounding check failed")

    class Broken:
        numbers = staticmethod(boom)

    monkeypatch.setattr(og, "numbers", og._use(Broken, "numbers"))
    report = og.check_answer("Sales rose.", [], {})
    assert not report.ok and report.problems == ["validator-error:numbers"]
