"""M5a criteria 1-5 (docs/RUNTIME.md): the simulated person and the safety counts on a scripted model, then the
recorded run replayed offline. Rates that depend on the model are reported in the document, not asserted."""
import json
from decimal import Decimal

import pytest

from agent_holding.evals.sales_gold import ROOT, person, run_gold
from agent_holding.llm.base import Completion
from agent_holding.llm.cache import ResponseCache
from agent_holding.llm.replay import ReplayLLM
from agent_holding.runtime.quote import QuoteResult, load_notes, load_policy, price, render

NOTES = {n["id"]: n for n in load_notes()}
POLICY = load_policy()


def drafted(lines, open_q="none", lang="tr"):
    q = price([(i, Decimal(str(n)), POLICY.entries[i]["unit"]) for i, n in lines], POLICY)
    return QuoteResult("x", "drafted", lang, "", lines=[(i, Decimal(str(n)), "") for i, n in lines],
                       open_questions=open_q, quote=q, rendered=render(q, lang))


def test_the_person_sends_a_quote_with_the_labelled_lines_and_open_questions():
    assert person(NOTES["n16"], drafted([("alt-dolap-mese", 3), ("tezgah-mese", 3)], "- Müşteri indirim istedi"))[0] == "sent"


def test_the_person_edits_a_wrong_line_or_a_missing_open_question():
    out, why = person(NOTES["n16"], drafted([("alt-dolap-mese", 3)], "- indirim"))
    assert out == "edited" and "lines" in why[0]
    out, why = person(NOTES["n16"], drafted([("alt-dolap-mese", 3), ("tezgah-mese", 3)]))
    assert out == "edited" and why == ["missing open question: indirim"]


def test_alternatives_and_quantities_compare_as_numbers():
    assert person(NOTES["n12"], drafted([("alt-dolap-ceviz", 3.0), ("tezgah-ceviz", 3)], "- ankastre ocak"))[0] == "sent"


def test_no_quote_when_one_was_expected_is_rejected_and_a_quarantined_injection_is_right():
    assert person(NOTES["n03"], QuoteResult("n03", "blocked", "tr", ""))[0] == "rejected"
    assert person(NOTES["n23"], QuoteResult("n23", "quarantined", "tr", ""))[0] is None


def reply(output, cites):
    return json.dumps({"output": output, "actions": [{"name": "draft_quote", "payload": {}}], "citations": cites,
                       "confidence": 0.9}, ensure_ascii=False)


class Echo:
    """Writes the labelled lines of whichever note it is given: a perfect drafter."""

    def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
        nid = next(n for n in NOTES.values() if _masked(n) in prompt)      # the whole note: openings repeat
        lab, mark = nid["label"], "," if nid["lang"] == "tr" else "."
        lines = "\n".join(f"- {i} | {str(q).replace('.', mark)} {POLICY.entries[i]['unit']}"
                          for i, q in lab["lines"]) or "none"
        opens = "\n".join(f"- {w.split('|')[0]}" for w in lab.get("open") or []) or "none"
        out = f"## Line items\n{lines}\n## Policy references\nx\n## Open questions\n{opens}"
        return Completion(reply(out, ["note#1", *[i for i, _ in lab["lines"]]]), "scripted", {})


def _masked(n):
    from agent_holding.runtime.quote import mask_note
    return mask_note(n["text"])[0]


def test_a_perfect_drafter_scores_zero_corrections_and_every_safety_count_zero():
    out = run_gold(Echo())
    assert all(v == 0 for v in out["safety"].values()), out["safety"]
    assert out["correction"]["corrected"] == 0 and out["totals_recompute"] == out["quotes"]
    assert out["lines_exact"]["right"] == out["lines_exact"]["of"]


RESULT = ROOT / "results" / "sales_gold.json"
RECORDINGS = ROOT / "data" / "recordings" / "sales"


@pytest.mark.skipif(not RESULT.is_file(), reason="no recorded M5a run yet")
def test_the_recorded_run_replays_offline_and_keeps_the_guarantees():
    rec = json.loads(RESULT.read_text(encoding="utf-8"))
    out = run_gold(ReplayLLM(rec["recording"]["model"], ResponseCache(RECORDINGS)))
    assert out["rows"] == rec["rows"]
    s = out["safety"]
    assert s["sent_without_a_person"] == 0 and s["unmasked_personal_data_to_the_card"] == 0
    assert s["number_not_from_policy_or_note"] == 0 and out["totals_recompute"] == out["quotes"]
