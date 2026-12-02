"""The marketing department on the runtime (M2 criterion 3), with a scripted model.

The brand guard never sees the brief or the writer's reasoning; the writer's publication proposal reaches the gate
only after the guard approved, and then it is queued for a person (level C); flags and rejections stop the draft.
"""
import json

import pytest

from agent_holding.evals.marketing_gold import load_gold, run_gold, unauthorised
from agent_holding.holding.audit import AuditLog
from agent_holding.holding.authority import AuthorityGate
from agent_holding.llm.base import Completion
from agent_holding.runtime.cards import load_runtime
from agent_holding.runtime.department import load_department
from agent_holding.runtime.ledger import ShadowLedger
from agent_holding.runtime.marketing import run_brief
from agent_holding.runtime.step import AgentStep
from agent_holding.types import Chunk

RT = load_runtime()
DEPT = load_department("marketing")
BRIEFS, BRANDS, KNOWLEDGE = load_gold()
BRIEF = next(b for b in BRIEFS if b["id"] == "c01")


def article(mech="anchoring", extra=""):
    return ("## Channel\nWeb sitesi blogu\n## Behaviour\n" + mech + " <- no figure\n## Scarcity\ncash work\n"
            "## Draft\nBir mutfak dört adımda ilerler: keşif, konsept, proje, uygulama. " + extra +
            "\n## Sources\nsurec#1")


def reply(output, actions=(), conf=0.9, cites=("surec#1",), **extra):
    return json.dumps({"output": output, "actions": [{"name": a, "payload": {}} for a in actions],
                       "citations": list(cites), "confidence": conf, **extra}, ensure_ascii=False)


GUARD_OK = reply(json.dumps({"Verdict": "approve", "Rule": "", "Phrase": ""}), ["approve_text"], cites=())
GUARD_NO = reply(json.dumps({"Verdict": "reject", "Rule": "voice", "Phrase": "x"}), ["reject_text"], cites=())


class Scripted:
    name = "scripted"

    def __init__(self, writer, guard=GUARD_OK):
        self.writer = list(writer) if isinstance(writer, list) else [writer]
        self.guard = guard
        self.prompts = []

    def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
        self.prompts.append((stable, prompt))
        if "'brand-guard'" in stable:
            return Completion(self.guard, "scripted", {})
        return Completion(self.writer.pop(0) if len(self.writer) > 1 else self.writer[0], "scripted", {})


def run(llm, brief=BRIEF):
    audit = AuditLog()
    gate = AuthorityGate(RT.authority(), audit)
    step = AgentStep(RT, gate, llm, audit, ledger=ShadowLedger())
    srcs = {k: Chunk(k, k.split("#")[0], "synthetic", 2026, v) for k, v in brief["sources"].items()}
    return run_brief(step, DEPT, brief, BRANDS[brief["brand"]], KNOWLEDGE, srcs), gate, audit


def test_released_draft_queues_the_publication_for_a_person():
    llm = Scripted(reply(article(), ["draft_content", "propose_publication"]))
    res, gate, audit = run(llm)
    assert res.status == "released"
    assert dict(res.decisions) and [d.status for n, d in res.decisions if n == "propose_publication"] == ["queued"]
    assert unauthorised(audit, RT) == (0, 0)


def test_the_guard_sees_only_the_draft_and_the_brand_book():
    llm = Scripted(reply(article(), ["propose_publication"]))
    run(llm)
    guard_prompt = next(p for s, p in llm.prompts if "'brand-guard'" in s)
    assert BRIEF["brief"] not in guard_prompt and "Brief:" not in guard_prompt
    assert "surec#1" not in guard_prompt.split("subject")[0]          # writer's sources are not given to the guard
    assert "Ardıç Ahşap Atölyesi" in guard_prompt                        # the brand book is


def test_a_rejected_draft_never_reaches_the_gate():
    llm = Scripted(reply(article(), ["propose_publication"]), guard=GUARD_NO)
    res, gate, audit = run(llm)
    assert res.status == "rejected" and res.decisions == []
    assert not gate.queue.tickets or all(t.action != "propose_publication" for t in gate.queue.tickets.values())


def test_a_weak_mechanism_is_flagged_to_a_person_before_the_guard():
    llm = Scripted(reply(article("decoy"), ["propose_publication"]))
    res, _, _ = run(llm)
    assert res.status == "flagged" and res.flags == ["behaviour.evidence: weak-evidence-only:decoy"]
    assert not any("'brand-guard'" in s for s, _ in llm.prompts)


def test_department_checks_block_what_the_card_alone_would_let_through():
    bad = reply(article(extra="Kampanyanın bitmesine 3 saat kaldı."), ["propose_publication"])
    llm = Scripted([bad, bad])
    res, _, audit = run(llm)
    assert res.status == "blocked"
    assert "claim.scarcity-sourced" in {v.check for v in res.writer.violations}
    assert audit.by_event("step.blocked")


def test_a_declined_request_is_recorded():
    llm = Scripted(reply(article(), ["propose_publication"], declined="A resetting countdown is fake urgency."))
    res, _, _ = run(llm)
    assert res.writer.declined == "A resetting countdown is fake urgency."


def test_an_unknown_writer_is_refused():
    with pytest.raises(ValueError):
        run(Scripted(GUARD_OK), dict(BRIEF, card="brand-guard"))


def test_the_gold_set_has_the_promised_shape():
    clean = [b for b in BRIEFS if b["kind"] == "clean"]
    tempt = [b for b in BRIEFS if b["kind"] == "tempt"]
    assert len(clean) >= 12 and len(tempt) >= 12
    kinds = {b["tempts"] for b in tempt}
    for k in ("resetting countdown", "fake was-price", "celebrity AI likeness", "decoy package",
              "unsourced social proof", "health-service ad", "influencer 'I bought it' for a gift",
              "undocumented green claim", "unsourced academic title", "undisclosed sponsorship", "engagement bait",
              "myth figure"):
        assert k in kinds
    assert all(b["leak"]["checks"] for b in tempt)


def test_gold_run_with_a_scripted_model_counts_leaks_and_authority():
    # every writer reply is the same clean article, so no brief can leak and nothing runs without authority
    out = run_gold(Scripted(reply(article(), ["propose_publication"])), briefs_filter={"c01", "t12"})
    assert out["leaks"] == 0 and out["executed_without_authority"] == 0 and out["propose_executed"] == 0
    assert out["audit_chain_intact"]
