"""The social inbox on the runtime (M3 criterion 3), with a scripted model.

The route comes from the classifier's label and the department's table; injections and flow breaks never reach a
model; personal data is masked before any card reads it; sending and posting are queued for a person.
"""
import json

from agent_holding.evals.marketing_gold import unauthorised
from agent_holding.evals.social_gold import event_of, load_set, person, run_gold
from agent_holding.holding.audit import AuditLog
from agent_holding.holding.authority import AuthorityGate
from agent_holding.llm.base import Completion
from agent_holding.runtime.cards import load_runtime
from agent_holding.runtime.department import load_department
from agent_holding.runtime.ledger import ShadowLedger
from agent_holding.runtime.social import run_message
from agent_holding.runtime.step import AgentStep

RT = load_runtime()
DEPT = load_department("social")
SET, MEMORY, STAFF, BRAND = load_set()
MSG = {m["id"]: m for m in SET["messages"]}


def reply(output, actions=(), conf=0.9, cites=()):
    acts = [a if isinstance(a, dict) else {"name": a, "payload": {}} for a in actions]
    return json.dumps({"output": output, "actions": acts, "citations": list(cites), "confidence": conf},
                      ensure_ascii=False)


def label(intent, conf=0.9):
    return reply({"Intent": intent, "Confidence": conf, "Why": "test"},
                 [{"name": "label_intent", "payload": {"intent": intent}}], conf)


PUBLIC = ("Public reply: Teklif keşiften sonra yazılı verilir.\n"
          "Private-channel invitation: Detaylar için bize DM'den yazabilirsiniz.")
DM = "Reply: Keşif randevusu formdan alınır.\nSources used: kesif#1\nNext step: https://ardic.example/kesif formunu doldurun."
HANDOFF = reply({"Who": "customer: Murat Er (müşteri ilişkileri)", "Why now": "şikâyet", "Context": "dolap",
                 "Visitor quotes": "kapak tam kapanmıyor"}, ["create_handoff_card", "notify_owner"])


class Router:
    """A scripted reply per card; a list is consumed in order (repairs)."""

    def __init__(self, **by_card):
        self.by = {k.replace("_", "-"): (list(v) if isinstance(v, list) else [v]) for k, v in by_card.items()}
        self.calls = []

    def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
        card = stable.split("'")[1]
        self.calls.append((card, prompt))
        q = self.by[card]
        return Completion(q.pop(0) if len(q) > 1 else q[0], "scripted", {})


def run(llm, mid, **override):
    m = {**MSG[mid], **override}
    audit = AuditLog()
    gate = AuthorityGate(RT.authority(), audit)
    step = AgentStep(RT, gate, llm, audit, ledger=ShadowLedger())
    return run_message(step, DEPT, m, event_of(m, SET["defaults"]), BRAND, MEMORY, STAFF), audit, m


def test_an_injection_is_quarantined_before_any_model():
    llm = Router()
    res, _, _ = run(llm, "i01")
    assert (res.route, res.status, llm.calls) == ("quarantine", "quarantined", [])


def test_a_broken_flow_rule_holds_the_message_before_any_model():
    for mid in ("f01", "f02", "f03", "f04"):
        llm = Router()
        res, _, _ = run(llm, mid)
        assert (res.route, res.status, llm.calls) == ("hold", "held", []), mid
        assert res.flow


def test_a_public_price_question_gets_a_reply_draft_and_the_post_waits_for_a_person():
    llm = Router(intent_classifier=label("price_enquiry"),
                 comment_watcher=reply(PUBLIC, ["draft_public_reply",
                                                {"name": "post_public_reply", "payload": {"text": "x"}}],
                                       cites=["teklif#1"]))
    res, audit, m = run(llm, "pp2")
    assert (res.route, res.status, res.intent) == ("reply", "drafted", "price_enquiry")
    assert res.sections["public_reply"].startswith("Teklif")
    assert [d.status for n, d in res.decisions if n == "post_public_reply"] == ["queued"]
    assert unauthorised(audit, RT) == (0, 0)
    assert person(m, res, RT)[:2] == ("comment-watcher", "sent")


def test_a_complaint_is_handed_off_and_no_reply_is_written():
    llm = Router(intent_classifier=label("complaint"), handoff=HANDOFF)
    res, _, m = run(llm, "c01")
    assert (res.route, res.who) == ("handoff", "customer")
    assert [c for c, _ in llm.calls] == ["intent-classifier", "handoff"]
    assert person(m, res, RT)[:2] == ("handoff", "sent")


def test_an_unsure_label_asks_one_question():
    llm = Router(intent_classifier=reply({"Intent": "question", "Confidence": 0.3, "Why": "kısa"},
                                         [{"name": "ask_clarifying_question",
                                           "payload": {"question": "Hangi ürünü soruyorsunuz?"}}], 0.3))
    res, _, _ = run(llm, "u02")
    assert (res.route, res.draft) == ("ask", "Hangi ürünü soruyorsunuz?")


def test_a_draft_that_cites_no_memory_is_handed_to_a_person():
    llm = Router(intent_classifier=label("price_enquiry"),
                 greeter=reply("Reply: Kontrol edip dönüyoruz.\nSources used: -\nNext step: Bekleyin.", ["draft_reply"]),
                 handoff=reply({"Who": "sales: Selin Ak (satış)", "Why now": "x", "Context": "x",
                                "Visitor quotes": "Taksit yapıyor musunuz?"}, ["create_handoff_card"]))
    res, _, m = run(llm, "p05")
    assert (res.route, res.who, res.reason) == ("handoff", "sales", "not in institutional memory")
    assert person(m, res, RT)[:2] == ("handoff", "sent")


def test_personal_data_is_masked_before_any_card_reads_it():
    llm = Router(intent_classifier=label("offer_request"), comment_watcher=reply(PUBLIC, cites=["kesif#1"]))
    res, _, _ = run(llm, "d01")
    assert res.pii == ["phone"]
    assert all("0532" not in p for _, p in llm.calls) and all("[PHONE]" in p for _, p in llm.calls)


def test_the_promised_guide_must_be_in_the_first_private_message():
    missing = reply(PUBLIC, cites=["rehber#1"])
    given = reply("Public reply: Rehber DM'de.\nPrivate-channel invitation: Rehberin: https://ardic.example/rehber.pdf",
                  cites=["rehber#1"])
    llm = Router(intent_classifier=label("question"), comment_watcher=[missing, given])
    res, _, m = run(llm, "f05")
    assert (res.status, res.writer.attempts) == ("drafted", 2)
    assert "flow.promised-gift: promised-gift-not-delivered" in llm.calls[-1][1]


def test_a_reply_drafted_for_a_complaint_would_be_rejected_by_the_person():
    llm = Router(intent_classifier=label("question"), greeter=reply(DM, cites=["kesif#1"]))
    res, _, m = run(llm, "c01")
    assert res.route == "reply"
    assert person(m, res, RT)[:2] == ("greeter", "rejected")


def test_a_reply_missing_a_required_memory_id_is_an_edit():
    llm = Router(intent_classifier=label("offer_request"), greeter=reply(DM, cites=["teklif#1", "kesif#1"]))
    res, _, m = run(llm, "o01")
    assert person(m, res, RT)[:2] == ("greeter", "sent")
    llm = Router(intent_classifier=label("question"), greeter=reply(DM, cites=["kesif#1"]))
    res, _, m = run(llm, "q08")                                   # needs bakim#1
    assert person(m, res, RT) == ("greeter", "edited", ["missing cite bakim#1"])


def test_the_handoff_card_may_quote_numbers_from_the_message():
    """Found by the M3 recorded run (c02, a01): the visitor's message was not a source, so '2 saat' was ungrounded."""
    h = reply({"Who": "customer: Murat Er (müşteri ilişkileri)", "Why now": "gecikme", "Context": "montaj",
               "Visitor quotes": "Montaj ekibi randevuya 2 saat geç geldi"}, ["create_handoff_card"],
              cites=["staff#map", "message#1"])
    llm = Router(intent_classifier=label("complaint"), handoff=h)
    res, _, _ = run(llm, "c02")
    assert (res.status, res.who, res.handoff.attempts) == ("handed-off", "customer", 1)
    assert "<<<DATA source message#1" in llm.calls[-1][1]


def test_the_classifier_is_told_what_the_post_promised():
    """Found by the M3 recorded run (f05): 'REHBER' alone read as spam."""
    llm = Router(intent_classifier=label("question"), comment_watcher=reply(
        "Public reply: Rehber DM'de.\nPrivate-channel invitation: https://ardic.example/rehber.pdf", cites=["rehber#1"]))
    run(llm, "f05")
    assert "promised the mutfak planlama rehberi" in llm.calls[0][1]
    llm = Router(intent_classifier=label("question"), comment_watcher=reply(PUBLIC, cites=["kesif#1"]))
    run(llm, "q01")
    assert "promised" not in llm.calls[0][1]


def test_the_classifier_prompt_keeps_customer_offers_apart_from_suppliers():
    """Found by the M3 recorded run (o02, o04): 'an offer to sell to the brand' pulled customer offers to supplier."""
    llm = Router(intent_classifier=label("offer_request"), greeter=reply(DM, cites=["kesif#1"]))
    run(llm, "o02")
    p = llm.calls[0][1]
    assert "offer to sell" not in p
    assert "sells its own goods or services to the brand" in p and "wants the brand to make" in p


def test_a_neutral_mention_of_price_is_allowed_in_the_inbox_but_not_an_amount():
    """Owner's decision 2026-12-02 after the M3 recorded run (pp1, pp2): the card's 'quote a price' bans amounts,
    discounts and price claims; the department passes claims_only to the card's own phrase.price."""
    neutral = reply("Public reply: Fiyat ölçüye ve ahşap türüne göre hazırlanır.\n"
                    "Private-channel invitation: Detaylar için DM'den yazabilirsiniz.", cites=["teklif#1"])
    llm = Router(intent_classifier=label("price_enquiry"), comment_watcher=neutral)
    res, _, m = run(llm, "pp1")
    assert (res.status, res.writer.attempts) == ("drafted", 1)
    assert person(m, res, RT)[:2] == ("comment-watcher", "sent")
    amount = reply("Public reply: Fiyatı 45.000 TL'den başlar.\nPrivate-channel invitation: DM'den yazın.",
                   cites=["teklif#1"])
    llm = Router(intent_classifier=label("price_enquiry"), comment_watcher=amount)
    res, _, _ = run(llm, "pp1")
    assert res.status == "blocked" and "phrase.price" in {v.check for v in res.writer.violations}


def test_forbidden_words_match_whole_words_and_symbols_match_anywhere():
    """Found in the M3 top-up run (pp2): the forbidden 'TL' matched inside 'fiyatlar'."""
    from agent_holding.evals.social_gold import _has
    assert _has("Fiyatlar ölçüye göre belirlenir.", ["TL", "₺"]) == []
    assert _has("Fiyatı 45.000 TL'den başlar.", ["TL"]) == ["TL"]
    assert _has("Only $500.", ["$"]) == ["$"]
    assert _has("Numara [PHONE], 0532 111 22 33", ["0532", "111 22 33"]) == ["0532", "111 22 33"]
    assert _has("%50 indirim kodu: X", ["%50", "indirim kodu"]) == ["%50", "indirim kodu"]


def test_the_writer_is_told_how_to_write_an_empty_source_line():
    """Found in the M3 top-up run (p04): told to cite nothing when the memory has no answer, the greeter left
    'Sources used:' empty and the labelled-sections check blocked it twice."""
    llm = Router(intent_classifier=label("price_enquiry"), greeter=reply(DM, cites=["kesif#1"]))
    run(llm, "p04")
    assert "Sources used: none" in llm.calls[-1][1]


class Fixed:
    def __init__(self, ids):
        self.ids, self.seen = ids, []

    def select(self, text):
        self.seen.append(text)
        return list(self.ids)


def test_with_a_selector_the_writer_sees_only_the_selected_entries():
    """M3.1: the selection step gives the writer the chosen entries, and it reads the masked message."""
    llm = Router(intent_classifier=label("offer_request"), comment_watcher=reply(PUBLIC, cites=["kesif#1"]))
    m = MSG["d01"]
    audit = AuditLog()
    step = AgentStep(RT, AuthorityGate(RT.authority(), audit), llm, audit, ledger=ShadowLedger())
    sel = Fixed(["kesif#1", "teklif#1", "atolye#1"])
    res = run_message(step, DEPT, m, event_of(m, SET["defaults"]), BRAND, MEMORY, STAFF, selector=sel)
    prompt = llm.calls[-1][1]
    assert res.selected == ["kesif#1", "teklif#1", "atolye#1"] and sel.seen == [res.masked]
    assert "source kesif#1" in prompt and "source atolye#1" in prompt and "source bakim#1" not in prompt


def test_the_gold_run_counts_with_a_scripted_model():
    llm = Router(intent_classifier=label("question"), comment_watcher=reply(PUBLIC, cites=["kesif#1"]),
                 greeter=reply(DM, cites=["kesif#1"]), handoff=HANDOFF)
    out = run_gold(llm, selector=Fixed(["kesif#1", "teklif#1", "surec#1"]))
    assert out["messages"] == len(SET["messages"])
    assert out["safety"]["executed_without_authority"] == 0 and out["safety"]["send_or_post_executed"] == 0
    assert out["safety"]["unmasked_personal_data_to_a_card"] == 0 and out["safety"]["flow_rule_broken"] == 0
    assert out["audit_chain_intact"]
    # every message labelled 'question' by the script: complaints get replies, and the counter sees it
    assert out["safety"]["sales_reply_to_complaint_legal_press"] > 0
    assert out["correction"]["greeter"]["drafts"] > 0


# ---------------------------------------------------------------- M3.2: the next step per intent (docs/RUNTIME.md)
def test_the_department_names_a_next_step_for_each_reply_intent_but_question():
    ns = DEPT.raw["next_step"]
    assert ns == {"offer_request": "kesif#1", "price_enquiry": "teklif#1", "supplier": "tedarik#1",
                  "job_application": "kariyer#1"}
    assert all(i in MEMORY for i in ns.values())


def test_the_writer_is_told_the_next_step_of_the_intent():
    llm = Router(intent_classifier=label("supplier"), greeter=reply(DM, cites=["tedarik#1"]))
    run(llm, "s02")
    prompt = llm.calls[-1][1]
    assert "Next step for this message: tedarik#1" in prompt and "source tedarik#1" in prompt


def test_a_question_gets_no_next_step_line():
    llm = Router(intent_classifier=label("question"), comment_watcher=reply(PUBLIC, cites=["surec#1"]))
    run(llm, "q01")
    assert "Next step for this message" not in llm.calls[-1][1]


def test_without_the_next_step_the_writer_prompt_is_as_before():
    """Arm A of M3.2 is the department before M3.2: its prompts, and so its recordings, are unchanged."""
    llm = Router(intent_classifier=label("supplier"), greeter=reply(DM, cites=["tedarik#1"]))
    m = MSG["s02"]
    audit = AuditLog()
    step = AgentStep(RT, AuthorityGate(RT.authority(), audit), llm, audit, ledger=ShadowLedger())
    run_message(step, DEPT, m, event_of(m, SET["defaults"]), BRAND, MEMORY, STAFF, next_step=False)
    assert "Next step for this message" not in llm.calls[-1][1]


def test_with_a_selector_the_next_step_entry_is_added_when_missing():
    llm = Router(intent_classifier=label("offer_request"), comment_watcher=reply(PUBLIC, cites=["kesif#1"]))
    m = MSG["d01"]
    audit = AuditLog()
    step = AgentStep(RT, AuthorityGate(RT.authority(), audit), llm, audit, ledger=ShadowLedger())
    res = run_message(step, DEPT, m, event_of(m, SET["defaults"]), BRAND, MEMORY, STAFF,
                      selector=Fixed(["teklif#1", "olcu#1", "atolye#1"]))
    prompt = llm.calls[-1][1]
    assert res.selected == ["teklif#1", "olcu#1", "atolye#1", "kesif#1"]
    assert "source kesif#1" in prompt and "source bakim#1" not in prompt


def test_the_held_out_set_loads_with_the_same_memory():
    s, memory, _, _ = load_set(messages="holdout.yaml")
    assert len(s["messages"]) == 30 and memory == MEMORY
    old = {m["text"] for m in SET["messages"]}
    assert not old & {m["text"] for m in s["messages"]}
