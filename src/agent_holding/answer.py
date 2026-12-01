"""Grounded answer generation: spotlighted sources in a cacheable prefix,
a strict JSON reply, and validation before anything is returned."""
from __future__ import annotations

import json
import re
from collections import Counter

from .llm.base import LLM
from .security.output_guard import GuardReport, check_answer, numbers
from .security.spotlight import RULES as SPOTLIGHT_RULES
from .security.spotlight import wrap_source
from .types import Answer, Hit

SYSTEM = f"""You are the research analyst of an investment holding. You answer questions about the
Management's Discussion and Analysis sections of SEC 10-K filings.

{SPOTLIGHT_RULES}

Rules:
- Use only the sources below. If they do not answer the question, set "insufficient": true.
- Every number you write must appear in a source you cite. Do not compute new figures.
- Write the answer in your own words. Copy numbers exactly, but do not copy whole sentences from the sources.
- Cite the source ids you used.
- Reply with JSON only: {{"answer": "<2-4 sentences>", "citations": ["<source id>", ...], "insufficient": false}}"""


def build_stable(hits: list[Hit], skill: str = "") -> str:
    sources = "\n\n".join(wrap_source(h.chunk) for h in hits)
    parts = [SYSTEM]
    if skill:
        parts.append("SKILL:\n" + skill)
    parts.append("SOURCES:\n" + sources)
    return "\n\n".join(parts)


def parse_reply(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model reply contained no JSON object")
    d = json.loads(m.group(0))
    if d.get("answer") is None and d.get("insufficient") is True:      # "the sources do not say" with no text
        d["answer"] = ""
    if not isinstance(d.get("answer"), str) or not isinstance(d.get("citations", []), list):
        raise ValueError("model reply did not match the answer schema")
    return d


def answer(llm: LLM, question: str, hits: list[Hit], skill: str = "", feedback: str = "") -> tuple[Answer, GuardReport]:
    stable = build_stable(hits, skill)
    prompt = f"QUESTION: {question}"
    if feedback:
        prompt += f"\n\nYour previous reply failed validation: {feedback}. Fix it using only the sources."
    c = llm.complete(stable, prompt)
    try:
        d = parse_reply(c.text)
    except ValueError as e:                       # keep the start of the reply so the failure can be read later
        raise ValueError(f"{e}; reply began {c.text[:200]!r}") from e
    ans = Answer(d["answer"], [str(x) for x in d.get("citations", [])], c.model,
                 refused=bool(d.get("insufficient")), usage=c.usage)
    given = {h.chunk.chunk_id: h.chunk for h in hits}
    report = check_answer(ans.text, ans.citations, given) if not ans.refused else GuardReport(True)
    return ans, report


def self_consistency(answers: list[Answer]) -> Answer:
    """Test-time compute: sample several answers and keep the one whose set of
    numbers the majority agrees on (ties: the earliest)."""
    if not answers:
        raise ValueError("no answers")
    keys = [frozenset(numbers(a.text)) for a in answers]
    top, _ = Counter(keys).most_common(1)[0]
    winner = answers[keys.index(top)]
    winner.notes.append(f"self-consistency: {keys.count(top)}/{len(answers)} samples agree")
    return winner
