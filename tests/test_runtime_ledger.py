"""Shadow ledger (docs/RUNTIME.md "Shadow mode", criterion 6): drafts vs what a person sent, hand-counted."""
import pytest

from agent_holding.holding import AuditLog, AuthorityGate
from agent_holding.runtime import load_runtime
from agent_holding.runtime.ledger import ShadowLedger

RT = load_runtime()
DAY = 86400.0
WEEK = 7 * DAY


def filled(now=100 * DAY):
    led = ShadowLedger(clock=lambda: now)
    # greeter: 10 drafts in the last 2 weeks -> 8 sent as is, 1 edited, 1 rejected  => 2/10
    for i in range(8):
        led.record("greeter", f"d{i}", "Merhaba!", "Merhaba!", segment="tr", at=now - DAY)
    led.record("greeter", "d8", "Hello!", "Hello there!", segment="en", at=now - DAY)
    led.record("greeter", "d9", "Hi", None, segment="en", at=now - DAY)
    # an old draft outside the 2-week window must not count
    led.record("greeter", "old", "x", None, segment="tr", at=now - 3 * WEEK)
    return led


def test_correction_rate_is_edited_or_rejected_over_total_in_the_window():
    r = filled().report(RT.cards["greeter"])
    assert (r.n, r.corrected, r.rate) == (10, 2, 0.2)


def test_rate_is_reported_per_segment_too():
    r = filled().report(RT.cards["greeter"])
    assert r.segments == {"tr": (8, 0, 0.0), "en": (2, 2, 1.0)}     # the total hides an all-wrong segment


def test_sent_text_identical_after_whitespace_is_not_a_correction():
    led = ShadowLedger(clock=lambda: 10 * DAY)
    led.record("greeter", "a", "Merhaba,  hoş geldiniz.", "Merhaba, hoş geldiniz. ", at=9 * DAY)
    assert led.report(RT.cards["greeter"]).corrected == 0


def test_promotion_is_refused_above_the_cards_limit():
    led = filled()
    gate = AuthorityGate(RT.authority(), AuditLog())
    d = led.propose_live(RT.cards["greeter"], gate)            # greeter max_correction_rate is below 0.2
    assert RT.cards["greeter"].max_correction_rate < 0.2
    assert d.status == "denied" and "greeter" not in led.live


def test_promotion_with_no_drafts_is_refused():
    led = ShadowLedger(clock=lambda: 10 * DAY)
    d = led.propose_live(RT.cards["greeter"], AuthorityGate(RT.authority(), AuditLog()))
    assert d.status == "denied" and "no drafts" in d.reason


def test_going_live_is_a_level_c_decision():
    now = 100 * DAY
    led = ShadowLedger(clock=lambda: now)
    for i in range(40):
        led.record("greeter", f"d{i}", "Merhaba!", "Merhaba!", at=now - DAY)
    audit = AuditLog()
    gate = AuthorityGate(RT.authority(), audit)
    d = led.propose_live(RT.cards["greeter"], gate)
    assert d.status == "queued" and "greeter" not in led.live    # nothing happens before a person decides
    gate.decide(d.ticket, approve=True, by="human_ops")
    assert "greeter" in led.live
    assert audit.by_event("ticket.approved")[-1]["data"]["action"] == "go_live"


def test_rejected_promotion_stays_in_shadow():
    now = 100 * DAY
    led = ShadowLedger(clock=lambda: now)
    for i in range(40):
        led.record("greeter", f"d{i}", "Merhaba!", "Merhaba!", at=now - DAY)
    gate = AuthorityGate(RT.authority(), AuditLog())
    d = led.propose_live(RT.cards["greeter"], gate)
    gate.decide(d.ticket, approve=False, by="human_ops")
    assert "greeter" not in led.live


def test_credibility_weight_pulls_a_small_sample_toward_the_department():
    """Buhlmann: Z = n / (n + K), K = within-card variance / between-card variance, estimated from the ledger.
    Hand count: three marketing-like cards with different rates; a card with few drafts gets a small Z."""
    now = 100 * DAY
    led = ShadowLedger(clock=lambda: now)
    def add(card, n, wrong):
        for i in range(n):
            led.record(card, f"{card}{i}", "a", None if i < wrong else "a", at=now - DAY)
    add("greeter", 40, 2)            # 0.05
    add("handoff", 40, 12)           # 0.30
    add("booking", 4, 0)             # 0.00 from only 4 drafts
    peers = ["greeter", "handoff", "booking"]
    z_small = led.report(RT.cards["booking"], peers=peers).z
    z_big = led.report(RT.cards["greeter"], peers=peers).z
    assert 0 < z_small < z_big <= 1
    r = led.report(RT.cards["booking"], peers=peers)
    assert r.rate == 0.0 and r.credible_rate > 0.0            # 0/4 is not trusted as zero


def test_without_peers_the_weight_is_not_invented():
    r = filled().report(RT.cards["greeter"])
    assert r.z is None and r.credible_rate is None


def test_ledger_persists_to_jsonl(tmp_path):
    path = tmp_path / "ledger.jsonl"
    led = ShadowLedger(path, clock=lambda: 10 * DAY)
    led.record("greeter", "a", "Merhaba", None, at=9 * DAY)
    again = ShadowLedger(path, clock=lambda: 10 * DAY)
    assert again.report(RT.cards["greeter"]).n == 1


def test_unknown_outcome_text_type_is_rejected():
    with pytest.raises(TypeError):
        ShadowLedger().record("greeter", "a", "x", 42)
