import json

import pytest

from agent_holding.holding import AuditLog, AuthorityGate, Fact, HookRegistry, Memory, SkillLibrary
from agent_holding.holding.hooks import HookBlock
from agent_holding.llm import BudgetExceeded, BudgetMeter

CARDS = {"workflow": {"actions": {"notify_team": "B", "send_external_message": "C", "log": "A"}},
         "governance": {"actions": {"propose_institutional_fact": "C"}}}


def gate(first_month=False):
    notes = []
    return AuthorityGate(CARDS, AuditLog(clock=lambda: 0.0), first_month, notes.append), notes


def test_audit_chain_detects_tampering(tmp_path):
    p = tmp_path / "audit.jsonl"
    log = AuditLog(p, clock=lambda: 1.0)
    for i in range(5):
        log.append("agent", "event", {"i": i})
    assert AuditLog(p).verify() == (True, None)
    lines = p.read_text(encoding="utf-8").splitlines()
    e = json.loads(lines[2])
    e["data"]["i"] = 99                                  # rewrite history
    lines[2] = json.dumps(e)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert AuditLog(p).verify() == (False, 2)


def test_levels_a_b_c():
    g, notes = gate()
    assert g.request("workflow", "log", {}, lambda p: "ok").status == "executed"
    assert g.request("workflow", "notify_team", {}, lambda p: "ok").status == "executed-notified"
    sent = []
    d = g.request("workflow", "send_external_message", {"to": "x"}, lambda p: sent.append(p) or "sent")
    assert d.status == "queued" and not sent                       # nothing leaves before approval
    assert g.decide(d.ticket, True, by="enes").status == "executed" and sent
    assert any("approval needed" in n for n in notes)


def test_rejected_ticket_never_runs():
    g, _ = gate()
    ran = []
    d = g.request("workflow", "send_external_message", {}, lambda p: ran.append(1))
    assert g.decide(d.ticket, False, by="enes").status == "denied" and not ran
    with pytest.raises(ValueError):
        g.decide(d.ticket, True, by="enes")


def test_first_month_mode_forces_everything_to_c():
    g, _ = gate(first_month=True)
    assert g.request("workflow", "log", {}, lambda p: "ok").status == "queued"


def test_action_not_on_card_is_denied():
    g, _ = gate()
    assert g.request("workflow", "wire_money", {}, lambda p: "ok").status == "denied"


def test_kill_switch_is_logged():
    g, _ = gate()
    g.kill("workflow", by="enes")
    assert g.request("workflow", "log", {}, lambda p: "ok").status == "denied"
    assert g.audit.by_event("agent.disabled")[0]["data"]["by"] == "enes"


def test_institutional_memory_needs_approval():
    g, _ = gate()
    m = Memory()
    d = m.propose_institutional(Fact("policy", "We never quote prices in chat.", ["board-2026-01"]), g)
    assert d.status == "queued" and not m.institutional
    g.decide(d.ticket, True, by="enes")
    assert len(m.institutional) == 1


def test_consolidation_merges_sources_and_drops_unsourced():
    m = Memory()
    assert m.consolidate([Fact("Acme", "Sales rose 7%.", ["a#1"]), Fact("Acme", "sales rose 7%", ["a#2"]),
                          Fact("Acme", "Rumour without source", [])]) == 1
    (fact,) = m.relationship.values()
    assert fact.sources == ["a#1", "a#2"]


def test_compaction_keeps_cited_numbers():
    m = Memory()
    m.note("assistant", "Net sales rose 7.0% on volume. Customers liked it.", ["a#1"])
    m.note("assistant", "Long chatter " * 200, [])
    m.note("user", "next question")
    m.note("assistant", "latest answer", ["b#1"])
    assert m.compact(max_chars=500, keep_last=2)
    assert m.task[0]["role"] == "summary" and "7.0%" in m.task[0]["text"] and "Customers" not in m.task[0]["text"]
    assert len(m.task) == 3


def test_task_memory_is_masked():
    m = Memory()
    m.note("user", "my email is someone@example.com")
    assert "someone@example.com" not in m.task[0]["text"]


def test_skills_progressive_disclosure():
    lib = SkillLibrary()
    assert len(lib.index().splitlines()) == len(lib.cards) >= 3
    card = lib.match("Compare Kellogg versus General Mills")
    assert card.name == "peer-comparison"
    assert "own citation" in lib.load(card)
    assert lib.match("hello there") is None


def test_hooks_run_in_order_and_can_block():
    hooks = HookRegistry()
    seen = []

    @hooks.on("pre_input", "first")
    def _a(ctx):
        seen.append("first")

    @hooks.on("pre_input", "second")
    def _b(ctx):
        raise HookBlock("pre_input", "no")

    with pytest.raises(HookBlock):
        hooks.run("pre_input", {})
    assert seen == ["first"]


def test_budget_meter_stops_spending():
    b = BudgetMeter({"analyst": 100})
    b.charge("analyst", 60)
    with pytest.raises(BudgetExceeded):
        b.charge("analyst", 50)
    assert b.remaining("analyst") == 40
