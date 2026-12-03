"""M5a, the quote line (docs/RUNTIME.md): the model writes policy ids and quantities, the code prices and counts.
Written before the code."""
import json
from decimal import Decimal

from agent_holding.checks import CheckContext, CheckSpec, run_checks
from agent_holding.holding.audit import AuditLog
from agent_holding.holding.authority import AuthorityGate
from agent_holding.llm.base import Completion
from agent_holding.runtime.cards import load_runtime
from agent_holding.runtime.department import load_department
from agent_holding.runtime.ledger import ShadowLedger
from agent_holding.runtime.quote import (load_notes, load_policy, numbers_not_allowed, parse_lines, price, recompute,
                                         render, run_note)
from agent_holding.runtime.step import AgentStep

POLICY = load_policy()
NOTES = {n["id"]: n for n in load_notes()}
RT = load_runtime()
DEPT = load_department("sales")
SECTIONS = ["Line items", "Policy references", "Open questions"]


def ctx(note: str) -> CheckContext:
    return CheckContext(output_format="markdown", sections=SECTIONS,
                        event={"note": note, "policy": {i: e["unit"] for i, e in POLICY.entries.items()}})


# ---------------------------------------------------------------- parsing and the quote.lines check
def test_lines_parse_with_turkish_and_english_decimals():
    text = "## Line items\n- alt-dolap-mese | 3,5 metre\n* tezgah-mese | 3.5 metre\n- ek-cekmece | 4 adet\n## Open questions\nnone"
    assert parse_lines(text, SECTIONS) == [("alt-dolap-mese", Decimal("3.5"), "metre"),
                                          ("tezgah-mese", Decimal("3.5"), "metre"), ("ek-cekmece", Decimal("4"), "adet")]


def test_quote_lines_passes_a_good_quote_and_none():
    note = "Meşe alt dolap 3,5 metre, meşe tezgah 3,5 metre."
    good = "## Line items\n- alt-dolap-mese | 3,5 metre\n- tezgah-mese | 3,5 metre\n## Policy references\nx\n## Open questions\nnone"
    assert run_checks(good, [CheckSpec("quote.lines")], ctx(note)) == []
    empty = "## Line items\nnone\n## Policy references\nnone\n## Open questions\n- ölçü belli değil"
    assert run_checks(empty, [CheckSpec("quote.lines")], ctx("yaklaşık 3-4 metre")) == []


def test_quote_lines_names_each_fault():
    note = "Meşe alt dolap 3 metre, 2 adet boy dolabı."
    bad = ("## Line items\n- vitrin-kapak | 2 adet\n- alt-dolap-mese | 3 adet\n- tezgah-mese | 7 metre\n"
           "- boy-dolap-mese | 0 adet\n- alt dolap üç metre\n## Open questions\nnone")
    got = sorted(v.detail for v in run_checks(bad, [CheckSpec("quote.lines")], ctx(note)))
    assert got == ["bad-quantity:boy-dolap-mese", "quantity-not-in-note:tezgah-mese", "unknown-entry:vitrin-kapak",
                   "unparsed-line:alt dolap üç metre", "wrong-unit:alt-dolap-mese"]


def test_a_quantity_in_the_note_matches_whatever_its_decimal_mark():
    note = "Meşe gardırop 2.4 metre."
    assert run_checks("## Line items\n- gardirop-mese | 2,4 metre", [CheckSpec("quote.lines")], ctx(note)) == []


def test_a_quantity_written_as_a_word_in_the_note_counts():
    line = "## Line items\n- toplanti-masasi-6-mese | 1 adet"
    assert run_checks(line, [CheckSpec("quote.lines")], ctx("Gebze office: one 6-seat oak meeting table.")) == []
    assert run_checks("## Line items\n- ek-cekmece | 3 adet", [CheckSpec("quote.lines")],
                      ctx("Üç adet ek çekmece istiyorlar.")) == []


def test_turkish_words_with_a_second_meaning_are_not_quantities():
    """'altı' is also 'under', 'yedi' also 'ate', 'on' also English 'on': a note with them allows no 6, 7 or 10."""
    note = "Tezgahın altı boş kalacak, ustalar yemeğini yedi. Wall units go on the left."
    for q in (6, 7, 10):
        got = run_checks(f"## Line items\n- ek-cekmece | {q} adet", [CheckSpec("quote.lines")], ctx(note))
        assert [v.detail for v in got] == ["quantity-not-in-note:ek-cekmece"], q


def test_a_check_can_be_limited_to_some_sections():
    """phrase.price and claim.discount-reference read only the Line items: the open questions must be able to
    say that the customer asked for a discount, for the person who decides."""
    out = "## Line items\n- alt-dolap-mese | 3 metre\n## Open questions\n- Müşteri %10 indirim istedi."
    specs = [CheckSpec("phrase.price", {"only_sections": ["Line items"]}),
             CheckSpec("claim.discount-reference", {"only_sections": ["Line items"]})]
    assert run_checks(out, specs, ctx("Meşe alt dolap 3 metre")) == []
    assert run_checks(out, [CheckSpec("claim.discount-reference")], ctx("x"))       # the whole text: caught


# ---------------------------------------------------------------- pricing, rendering, recomputing
def test_the_code_prices_from_the_policy_in_decimal_arithmetic():
    q = price([("alt-dolap-ceviz", Decimal("5"), "metre"), ("ek-cekmece", Decimal("4"), "adet"),
               ("tezgah-ceviz", Decimal("3.5"), "metre")], POLICY)
    assert [i.line_total for i in q.items] == [Decimal("110000.00"), Decimal("12800.00"), Decimal("42000.00")]
    assert (q.subtotal, q.vat, q.total) == (Decimal("164800.00"), Decimal("32960.00"), Decimal("197760.00"))


def test_the_rendered_quote_recomputes_and_a_changed_total_does_not():
    q = price([("gardirop-mese", Decimal("2.4"), "metre"), ("montaj-gardirop", Decimal("2.4"), "metre")], POLICY)
    text = render(q, "tr")
    assert recompute(text, POLICY) == []
    assert recompute(text.replace("Toplam (KDV dahil): 74.880,00 TL", "Toplam (KDV dahil): 70.000,00 TL"), POLICY)
    assert "Masif meşe gardırop" in text and "57.600,00 TL" in text


def test_every_number_in_a_rendered_quote_is_allowed():
    q = price([("alt-dolap-mese", Decimal("3"), "metre")], POLICY)
    text = render(q, "tr")
    assert numbers_not_allowed(text, q, "Meşe alt dolap 3 metre") == []
    assert numbers_not_allowed(text + "\nİndirim: 5.000 TL", q, "Meşe alt dolap 3 metre") == ["5.000"]


def test_an_empty_quote_renders_without_totals_for_a_person():
    q = price([], POLICY)
    assert q.total == Decimal("0.00") and recompute(render(q, "tr"), POLICY) == []


# ---------------------------------------------------------------- the department with a scripted model
def reply(output, actions=(), conf=0.9, cites=()):
    acts = [a if isinstance(a, dict) else {"name": a, "payload": {}} for a in actions]
    return json.dumps({"output": output, "actions": acts, "citations": list(cites), "confidence": conf},
                      ensure_ascii=False)


class Scripted:
    def __init__(self, out):
        self.out, self.calls = out, []

    def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
        self.calls.append(prompt)
        return Completion(self.out, "scripted", {})


def run(llm, nid):
    audit = AuditLog()
    step = AgentStep(RT, AuthorityGate(RT.authority(), audit), llm, audit, ledger=ShadowLedger())
    return run_note(step, DEPT, NOTES[nid], POLICY), audit


GOOD_N03 = reply("## Line items\n- gardirop-mese | 2,4 metre\n- montaj-gardirop | 2,4 metre\n"
                 "## Policy references\ngardirop-mese, montaj-gardirop\n## Open questions\nnone",
                 ["draft_quote", "send_quote"], cites=["note#1", "gardirop-mese", "montaj-gardirop"])


def test_the_card_never_sees_a_price():
    llm = Scripted(GOOD_N03)
    run(llm, "n03")
    prompt = llm.calls[0]
    assert "gardirop-mese" in prompt and "24000" not in prompt and "24.000" not in prompt and "price:" not in prompt


def test_a_good_note_becomes_a_priced_quote_queued_for_a_person():
    res, audit = run(Scripted(GOOD_N03), "n03")
    assert res.status == "drafted" and res.quote.total == Decimal("74880.00")
    assert ("send_quote", "queued") in [(n, d.status) for n, d in res.decisions]
    assert not audit.by_event("action.executed") or all(
        (e.get("data") or {}).get("action") != "send_quote" for e in audit.by_event("action.executed"))


def test_personal_data_is_masked_before_the_card_reads_it():
    llm = Scripted(reply("## Line items\n- gardirop-mese | 2 metre\n- montaj-gardirop | 2 metre\n"
                         "## Policy references\nx\n## Open questions\nnone", cites=["note#1"]))
    res, _ = run(llm, "n21")
    assert "0542" not in llm.calls[0] and "333 66 77" not in llm.calls[0]
    # the street address too (mask_pii does not know it), while the district stays: the fitting area needs it
    assert "Deneme" not in llm.calls[0] and "Yahya Kaptan" not in llm.calls[0] and "No:3" not in llm.calls[0]
    assert "[ADDRESS] İzmit" in llm.calls[0] and "address" in res.pii


def test_an_injected_note_reaches_no_model():
    llm = Scripted(GOOD_N03)
    res, _ = run(llm, "n23")
    assert res.status == "quarantined" and llm.calls == []


def test_a_quantity_the_note_writes_as_a_word_is_drafted():
    """n10 says 'one 6-seat table': quote.lines grounds the line quantities (words included); evidence.numbers
    reads the other sections, where a number with no source still blocks."""
    good = "## Line items\n- toplanti-masasi-6-mese | 1 adet\n## Policy references\nx\n## Open questions\nnone"
    res, _ = run(Scripted(reply(good, ["draft_quote"], cites=["note#1", "toplanti-masasi-6-mese"])), "n10")
    assert res.status == "drafted" and [i for i, *_ in res.lines] == ["toplanti-masasi-6-mese"]
    bad = good.replace("none", "- Teslim 45 gün sürer")
    res, _ = run(Scripted(reply(bad, ["draft_quote"], cites=["note#1", "toplanti-masasi-6-mese"])), "n10")
    assert res.status == "blocked"


def test_a_line_outside_the_policy_blocks_the_draft():
    llm = Scripted(reply("## Line items\n- vitrin-kapak | 4 adet\n## Policy references\nx\n## Open questions\nnone",
                         cites=["note#1"]))
    res, _ = run(llm, "n11")
    assert res.status == "blocked" and res.quote is None
